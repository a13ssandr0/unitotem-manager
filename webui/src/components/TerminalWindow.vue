<template>
  <FloatingWindow v-model="open" :title="title" icon="mdi-console" :width="760" :height="460">
    <!-- the button must not take the focus: the tap would blur the terminal before the click reads whether the keyboard is open -->
    <template v-if="coarse" #titlebar>
      <button type="button" class="term-btn" :class="{on: keyboardOpen}" :title="keyboardOpen ? 'Hide keyboard' : 'Show keyboard'"
              @pointerdown.prevent @mousedown.prevent @click="toggleKeyboard">
        <v-icon>{{ keyboardOpen ? 'mdi-keyboard-off-outline' : 'mdi-keyboard-outline' }}</v-icon>
      </button>
    </template>
    <div class="terminal-body">
      <div ref="host" class="terminal-host"></div>
      <div v-if="coarse && keyboardOpen" class="term-keys">
        <!-- pointerdown is cancelled: a tap on these keys must not take the focus (and the keyboard) away from the terminal -->
        <button v-for="k in KEYS" :key="k.label" type="button" :class="{on: k.ctrl && ctrl}" :aria-label="k.name"
                @pointerdown.prevent="pressKey(k)">{{ k.label }}</button>
      </div>
    </div>
  </FloatingWindow>
</template>

<script setup>
/**
 * A terminal in a floating window, over the /terminal websocket: the shell of the web user's own account, no second
 * login. A one-time token (POST /terminal/token, needs the session) is the first frame of the websocket. The connection
 * exists only while the window is open.
 */
import {nextTick, onBeforeUnmount, ref, watch} from 'vue'
import {ctrlChar} from '@/utils/windowGeometry'
import {Terminal} from '@xterm/xterm'
import {FitAddon} from '@xterm/addon-fit'
import '@xterm/xterm/css/xterm.css'
import FloatingWindow from '@/components/FloatingWindow.vue'

const open = defineModel({type: Boolean, default: false})
const host = ref(null)
// The title is whatever the shell asks for (user@host: directory), like any terminal emulator
const title = ref('Terminal')

let term = null
let fit = null
let socket = null
let observer = null

const encoder = new TextEncoder()

// A phone or tablet (touch is the main pointer): the terminal does not take the focus when it opens, because that would
// raise the on-screen keyboard at once; a tap on it (or the keyboard button of the title bar) does.
const coarse = window.matchMedia?.('(pointer: coarse)').matches ?? false
const keyboardOpen = ref(false)
const ctrl = ref(false)
const KEYS = [
  {label: 'Esc', name: 'Escape', send: '\x1b'},
  {label: 'Tab', name: 'Tab', send: '\t'},
  {label: 'Ctrl', name: 'Control', ctrl: true},
  {label: '←', name: 'Left', send: '\x1b[D'},
  {label: '↑', name: 'Up', send: '\x1b[A'},
  {label: '↓', name: 'Down', send: '\x1b[B'},
  {label: '→', name: 'Right', send: '\x1b[C'},
]

function toggleKeyboard() {
  if (!term) return
  if (keyboardOpen.value) term.textarea?.blur()
  else term.focus()
}
function pressKey(k) {
  if (k.ctrl) { ctrl.value = !ctrl.value; return }
  send(k.send)
}
function send(data) {
  if (socket?.readyState === WebSocket.OPEN) socket.send(encoder.encode(data))
}
const onFocusChange = () => { keyboardOpen.value = !!term?.textarea && document.activeElement === term.textarea }

function sendSize() {
  if (socket?.readyState === WebSocket.OPEN && term) {
    socket.send(JSON.stringify({resize: [term.cols, term.rows]}))
  }
}

async function connect() {
  term = new Terminal({cursorBlink: true, fontSize: 14, convertEol: false, scrollback: 2000,
    theme: {background: '#000000'}})
  fit = new FitAddon()
  term.loadAddon(fit)
  term.open(host.value)
  term.textarea.addEventListener('focus', onFocusChange)
  term.textarea.addEventListener('blur', onFocusChange)
  term.onTitleChange(t => { title.value = t || 'Terminal' })
  title.value = 'Terminal'
  fit.fit()

  let token
  try {
    const reply = await fetch('/terminal/token', {method: 'POST', credentials: 'same-origin'})
    if (!reply.ok) throw new Error((await reply.json().catch(() => ({}))).detail || reply.statusText)
    token = (await reply.json()).token
  } catch (e) {
    term.write(`\x1b[2m[cannot open the terminal: ${e.message}]\x1b[0m\r\n`)
    return
  }
  if (!term) return          // the window was closed meanwhile

  socket = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/terminal`)
  socket.binaryType = 'arraybuffer'
  socket.onopen = () => { socket.send(JSON.stringify({token})); sendSize(); if (!coarse) term.focus() }
  socket.onmessage = (e) => term.write(typeof e.data === 'string' ? e.data : new Uint8Array(e.data))
  socket.onclose = (e) => {
    // The shell ended (logout, Ctrl+D, exit): there is nothing left to show, the window goes with it
    if (e.reason === 'Session ended') {
      open.value = false
      return
    }
    term?.write(`\r\n\x1b[2m[connection closed${e.reason ? ': ' + e.reason : ''}]\x1b[0m\r\n`)
  }
  term.onData(data => {
    // Ctrl of the extra-keys row applies to the next key typed
    if (ctrl.value) { ctrl.value = false; data = ctrlChar(data) }
    send(data)
  })
  term.onResize(sendSize)

  // The window can be resized by the user: refit the terminal to it
  observer = new ResizeObserver(() => {
    // Never fit to a box that is (nearly) empty: that shrinks the terminal to a couple of columns and the text is lost
    if (host.value && host.value.clientWidth > 100 && host.value.clientHeight > 50) {
      try { fit.fit() } catch { /* not laid out yet */ }
    }
  })
  observer.observe(host.value)
}

function disconnect() {
  observer?.disconnect()
  observer = null
  socket?.close()
  socket = null
  term?.dispose()
  term = null
  keyboardOpen.value = false
  ctrl.value = false
}

watch(open, async (isOpen) => {
  if (isOpen) {
    await nextTick()
    connect()
  } else {
    disconnect()
  }
})

onBeforeUnmount(disconnect)
</script>

<style scoped>
.terminal-body {
  display: flex;
  flex-direction: column;
  width: 100%;
  height: 100%;
  background: #000;
}
.terminal-host {
  flex: 1;
  min-height: 0;
  width: 100%;
  background: #000;
  padding: 4px;
  box-sizing: border-box;
}
.term-btn {
  width: 24px;
  height: 24px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: 0;
  border-radius: 50%;
  background: transparent;
  color: inherit;
  cursor: pointer;
  padding: 0;
}
@media (pointer: coarse) { .term-btn { width: 40px; height: 40px; } }
.term-btn .v-icon { font-size: 16px !important; width: 16px; height: 16px; }
.term-btn.on { background: rgba(var(--v-theme-on-surface), 0.12); }
.term-keys {
  flex: none;
  display: flex;
  gap: 4px;
  padding: 4px;
  background: #1c1c1c;
}
.term-keys button {
  flex: 1;
  height: 36px;
  border: 0;
  border-radius: 4px;
  background: #3a3a3a;
  color: #fff;
  font: inherit;
  font-size: 14px;
}
.term-keys button.on { background: rgb(var(--v-theme-primary)); }
</style>
