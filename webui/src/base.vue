<template>
  <v-app>
    <v-app-bar app clipped-left :class="connected ? 'app-bar-border' : 'app-bar-border-disconnected'">
      <v-app-bar-nav-icon @click.stop="drawer = !drawer"></v-app-bar-nav-icon>
      <v-toolbar-title class="app-bar-title d-none d-sm-block">UniTotem @ {{ hostname }}</v-toolbar-title>
      <v-spacer></v-spacer>
      <NavProgress />
      <v-btn v-if="hasTerminal" icon title="Terminal" @click="terminalOpen = true">
        <v-icon>mdi-console</v-icon>
      </v-btn>
      <v-btn v-if="hasTerminal" icon title="Watch the screen" @click="vncOpen = true">
        <v-icon>mdi-monitor-eye</v-icon>
      </v-btn>
      <NotificationMenu />
      <NotificationToasts />
      <v-menu offset-y v-model="userMenu" :close-on-content-click="false">
        <template v-slot:activator="{ props }">
          <v-btn v-bind="props" class="text-none app-bar-button">
            {{ logged_user.name }}
            <v-icon end>mdi-menu-down</v-icon>
          </v-btn>
        </template>
        <v-list class="user-menu">
          <v-list-item class="user-menu-theme">
            <v-btn-toggle v-model="themeMode" mandatory divided density="comfortable" variant="outlined" color="primary" class="d-flex">
              <v-btn value="light" title="Light" aria-label="Light theme" class="flex-grow-1"><v-icon>mdi-weather-sunny</v-icon></v-btn>
              <v-btn value="auto" title="Automatic" aria-label="Automatic theme" class="flex-grow-1"><v-icon>mdi-brightness-auto</v-icon></v-btn>
              <v-btn value="dark" title="Dark" aria-label="Dark theme" class="flex-grow-1"><v-icon>mdi-weather-night</v-icon></v-btn>
            </v-btn-toggle>
          </v-list-item>
          <v-divider v-if="allowed('Power/reboot') || allowed('Power/suspend') || allowed('Power/poweroff')"></v-divider>
          <v-list-item v-if="allowed('Power/reboot')" prepend-icon="mdi-restart" title="Restart"
                       @click="userMenu = false; rebootDialog = true"></v-list-item>
          <v-list-item v-if="allowed('Power/suspend')" prepend-icon="mdi-power-sleep" title="Suspend"
                       @click="userMenu = false; suspendDialog = true"></v-list-item>
          <v-list-item v-if="allowed('Power/poweroff')" prepend-icon="mdi-power" title="Power off"
                       @click="userMenu = false; powerOffDialog = true"></v-list-item>
          <v-divider></v-divider>
          <v-list-item prepend-icon="mdi-logout" title="Logout" :href="'/logout'"
                       @click="terminalOpen = false; vncOpen = false"></v-list-item>
        </v-list>
      </v-menu>
    </v-app-bar>

    <v-navigation-drawer v-model="drawer" app clipped>
      <v-list density="compact" color="primary">
        <v-list-item v-if="allowed('Scheduler/playlists')" to="/" exact prepend-icon="mdi-view-dashboard" title="Scheduler"></v-list-item>
        <v-list-item v-if="allowed('Viewers/list')" to="/viewers" prepend-icon="mdi-monitor-multiple" title="Viewers"></v-list-item>

        <v-divider class="my-2"></v-divider>
        <v-list-subheader v-if="visibleTabs.length">Settings</v-list-subheader>
        <v-list-item
          v-for="(tab, i) in visibleTabs"
          :key="i"
          :to="'/settings/' + tab.id"
          :prepend-icon="tab.icon"
          :title="tab.name"
          class="sub-item"
        >
          <template v-slot:append v-if="tab.id === 'updates' && updateInfo?.available">
            <v-badge dot color="red" inline></v-badge>
          </template>
        </v-list-item>
        <v-divider class="my-2"></v-divider>

        <v-list-item to="/info" prepend-icon="mdi-information" title="Info"></v-list-item>
      </v-list>

      <template v-slot:append>
        <div class="pa-2 text-caption">
          <v-divider class="mb-2"></v-divider>
          <div class="mt-2" v-if="disp_size">Display: {{ disp_size.width }}x{{ disp_size.height }}</div>
          <div class="mt-2" v-else>Display: disconnected</div>
          <div>
            <a href="https://github.com/a13ssandr0/unitotem" target="_blank" rel="noopener noreferrer"
               class="text-high-emphasis">
              <v-icon size="small">mdi-github</v-icon>
              <span>Unitotem</span>
            </a>
            {{ unitotem_version }} by a13ssandr0
          </div>
        </div>
      </template>
    </v-navigation-drawer>

    <v-main>
      <div class="main-content px-2 pt-2">
        <router-view v-if="routeAllowed"/>
      </div>
    </v-main>

    <WindowTaskbar />
    <TerminalWindow v-if="hasTerminal" v-model="terminalOpen" />
    <VncWindow v-if="hasTerminal" v-model="vncOpen" />

    <v-dialog v-model="rebootDialog" max-width="fit-content">
      <v-card class="pa-2 pb-0 rounded-lg">
        <v-card-title class="text-h5">Are you sure you want to reboot?</v-card-title>
        <v-card-text>This will reboot the system.</v-card-text>
        <v-card-actions>
          <v-spacer></v-spacer>
          <v-btn variant="text" @click="rebootDialog = false">Cancel</v-btn>
          <v-btn color="red-darken-1" variant="text" @click="rebootDialog = false; api.Power.reboot()">Reboot</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <v-dialog v-model="powerOffDialog" max-width="fit-content">
      <v-card class="pa-2 pb-0 rounded-lg">
        <v-card-title class="text-h5">Are you sure you want to power off?</v-card-title>
        <v-card-text>This will power off the system.</v-card-text>
        <v-card-actions>
          <v-spacer></v-spacer>
          <v-btn variant="text" @click="powerOffDialog = false">Cancel</v-btn>
          <v-btn color="red-darken-1" variant="text" @click="powerOffDialog = false; api.Power.poweroff()">Power Off</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <SuspendDialog v-if="allowed('Power/suspend')" v-model="suspendDialog" />

    <v-snackbar v-model="errorSnack" color="error" :timeout="8000" multi-line>
      <span class="error-snack-text">{{ errorText }}</span>
    </v-snackbar>

    <v-dialog :model-value="askTelemetry" persistent max-width="440">
      <v-card class="pa-4 rounded-lg">
        <TelemetryChoice @choose="share => api.Settings.Telemetry.set_choice({share})"></TelemetryChoice>
      </v-card>
    </v-dialog>

    <v-dialog :model-value="showReconnect" persistent max-width="400" class="reconnect-dialog">
      <v-card class="pa-4 d-flex align-center">
        <v-progress-circular indeterminate color="primary" size="64" class="mt-4"></v-progress-circular>
        <span class="text-h6 mt-6">Reconnecting...</span>
        <span class="mt-2">If the problem persists try reloading the page</span>
      </v-card>
    </v-dialog>
  </v-app>
</template>

<script setup>
import {onMounted, onUnmounted, ref, computed, watch} from 'vue'
import {useDisplay, useTheme} from 'vuetify'
import {useRoute, useRouter} from 'vue-router'
import TerminalWindow from '@/components/TerminalWindow.vue'
import VncWindow from '@/components/VncWindow.vue'
import WindowTaskbar from '@/components/WindowTaskbar.vue'
import SuspendDialog from '@/components/SuspendDialog.vue'
import NavProgress from '@/components/NavProgress.vue'
import NotificationMenu from '@/components/NotificationMenu.vue'
import NotificationToasts from '@/components/NotificationToasts.vue'
import TelemetryChoice from '@/components/TelemetryChoice.vue'
import {needsChoice} from '@/telemetry-core'
import {api, attach, canCall, dispatch, initialCommands, loadSchema, notifyOpen, send} from '@/api'

// Window event carrying the error message of a failed command (its `detail` is the message; see onApiError in the pages)
const API_ERROR_EVENT = 'unitotem:api-error'

const theme = useTheme()
const router = useRouter()
const route = useRoute()

const themeMode = ref(localStorage.getItem('themeMode') || 'auto')

const userMenu = ref(false)

function applyTheme() {
  localStorage.setItem('themeMode', themeMode.value)
  if (themeMode.value === 'auto') {
    theme.change(window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light')
  } else {
    theme.change(themeMode.value)
  }
}

watch(themeMode, applyTheme)

const mediaQuery = window.matchMedia('(prefers-color-scheme: dark)')
function handleSystemThemeChange(e) {
  if (themeMode.value === 'auto') {
    theme.change(e.matches ? 'dark' : 'light')
  }
}
mediaQuery.addEventListener('change', handleSystemThemeChange)

applyTheme()

const {lgAndUp} = useDisplay()
const drawer = ref(lgAndUp.value)
const rebootDialog = ref(false)
const powerOffDialog = ref(false)
const suspendDialog = ref(false)

const hostname = ref(window.__INITIAL_STATE__.hostname)
// The terminal and the view of the screen are offered by the node plugin: a server without it has neither to open
const hasNode = Boolean(window.__INITIAL_STATE__.plugins?.includes('node'))
const hasTerminal = computed(() => hasNode && logged_user.value.perms?.includes('admin'))
const unitotem_version = ref(window.__INITIAL_STATE__.ut_vers)
const logged_user = ref({name: 'user', perms: null})
const disp_size = ref(null)
const connected = ref(false)
// The overlay appears only when the link stays down: a drop that heals at once (a network change in the browser) shows nothing
const RECONNECT_OVERLAY_MS = 2000
const showReconnect = ref(false)
let overlayTimer = null
let retryMs = 500
function setConnected(up) {
  connected.value = up
  if (up) {
    clearTimeout(overlayTimer)
    overlayTimer = null
    showReconnect.value = false
  } else if (overlayTimer === null && !showReconnect.value) {
    // armed once per outage: failed attempts in a row must not push it back
    overlayTimer = setTimeout(() => { overlayTimer = null; showReconnect.value = !connected.value }, RECONNECT_OVERLAY_MS)
  }
}
const errorSnack = ref(false)
const errorText = ref('')

// `needs` is the API function that decides whether a user can use the page (its permissions come from the server)
const tabs = ref([
  {id: 'audio', name: 'Audio', icon: 'mdi-speaker', needs: 'Settings/Audio/devices'},
  {id: 'display', name: 'Display', icon: 'mdi-monitor', needs: 'Settings/Display/displays'},
  {id: 'remote', name: 'Remote control', icon: 'mdi-remote', needs: 'Settings/Remote/mode'},
  {id: 'users', name: 'Users', icon: 'mdi-account-key', needs: 'Settings/Security/users'},
  {id: 'timers', name: 'Timers', icon: 'mdi-alarm', needs: 'Settings/Timers/jobs'},
  {id: 'datetime', name: 'Date and time', icon: 'mdi-clock-outline', needs: 'Settings/DateTime/status'},
  {id: 'network', name: 'Network', icon: 'mdi-ethernet', needs: 'Settings/Network/devices'},
  {id: 'updates', name: 'Updates', icon: 'mdi-update', needs: 'Settings/Update/status'},
  {id: 'telemetry', name: 'Usage data', icon: 'mdi-chart-line', needs: 'Settings/Telemetry/payload'},
  {id: 'backup', name: 'Backup and restore', icon: 'mdi-history', needs: 'Settings/Security/users'},
  {id: 'benchmark', name: 'Benchmark', icon: 'mdi-speedometer', needs: 'Settings/Benchmark/status'},
])

const terminalOpen = ref(false)
const vncOpen = ref(false)
// Updates are offered by the node plugin: without it there is nothing to ask. The navbar hint is a notification now
// (see NotificationMenu); this only feeds the dot next to the Updates entry of the menu
const updateInfo = api.Settings.Update.availability.use({pick: 'availability', init: hasNode})

const allowed = (needs) => canCall(needs, logged_user.value)

// Nobody has answered the usage-statistics question yet: an administrator must, before using the pages. The server
// pushes the answer to every administrator page, which closes the question at once.
const telemetry = api.Settings.Telemetry.status.use({initial: null})
const askTelemetry = computed(() => needsChoice(telemetry.value, logged_user.value))
const visibleTabs = computed(() => tabs.value.filter(tab => allowed(tab.needs)))

// The first page the user may open, for when they land on one they may not (a bookmark, a typed address)
const pagePermissions = computed(() => [
  ['/', 'Scheduler/playlists'],
  ['/viewers', 'Viewers/list'],
  ...tabs.value.map(tab => ['/settings/' + tab.id, tab.needs]),
])
// Pages are not mounted before the user is known and allowed to use them: a page asks for its data as soon as
// it appears, and a refusal for something the user was never meant to open would show up as an error
const routeAllowed = computed(() => {
  if (!logged_user.value.perms) return false
  const page = pagePermissions.value.find(([path]) => path === route.path)
  return !page || allowed(page[1])
})

watch([() => route.path, logged_user, pagePermissions], () => {
  const page = pagePermissions.value.find(([path]) => path === route.path)
  if (page && !allowed(page[1])) {
    const first = pagePermissions.value.find(([, needs]) => allowed(needs))
    router.replace(first ? first[0] : '/info')
  }
})

let ws = null;

attach((target, args) => ws.send(JSON.stringify({...args, target})), () => connected.value)

api.Settings.Network.hostname.on(data => {
  hostname.value = data.hostname
  document.title = data.hostname + ' - UniTotem Manager'
}, {init: hasNode})

api.Settings.Security.current_user.on(data => {
  logged_user.value = data
}, {init: true})

api.Settings.Display.bounds.on(data => {
  disp_size.value = (data.width && data.height) ? data : null
})

// Every start of the manager has its own id (served with the page, repeated by the websocket on each connection): a page that holds
// a different one was loaded before the manager restarted (an update, a deploy) and may be an old copy kept by the browser,
// so it is fetched again past the cache and reloaded. Once per id: if the page is still the old one the reload is not repeated.
async function reloadFresh(boot) {
  const KEY = 'unitotem-boot-reload'
  try {
    if (sessionStorage.getItem(KEY) === boot) return
    sessionStorage.setItem(KEY, boot)
  } catch { /* storage unavailable: reload anyway */ }
  try { await fetch(window.location.href, {cache: 'reload', credentials: 'same-origin'}) } catch { /* offline: reload anyway */ }
  window.location.reload()
}

function connectWs() {
  ws = new WebSocket(`/ws`)
  ws.onopen = () => {
    setConnected(true)
    retryMs = 500
    initialCommands().forEach(cmd => send(cmd))
    // getBounds requires a viewer_id; the navbar shows this device's own
    // local screen, not an arbitrary/remote one.
    if (hasNode) api.Settings.Display.bounds({viewer_id: 'local-webview', window_id: 0})
    notifyOpen()
  }
  ws.onmessage = e => {
    const data = JSON.parse(e.data)
    if (data.target === 'connected' && data.boot && window.__BOOT_ID__ && data.boot !== window.__BOOT_ID__) {
      reloadFresh(data.boot)      // this page comes from an earlier start of the manager
      return
    }
    if (Object.hasOwn(data, 'error')) {
      // Whoever sent the failing command gets this, nobody else
      console.error(data.target + ' returned ' + data.error, data.extra ?? '')
      errorText.value = errorMessage(data.error, data.extra)
      errorSnack.value = true
      // The failing command's own target is the page's: pages that must reset a spinner on failure listen for it (onApiError)
      window.dispatchEvent(new CustomEvent(API_ERROR_EVENT, {detail: data}))
      return
    }
    dispatch(data)
  }
  ws.onclose = (e) => {
    setConnected(false)
    if (e.reason === 'Not Authenticated') {
      // The server ended this session (the password changed, the account is gone): the cookie no longer works, so reloading
      // lands on the login page. Courtesy only: the session is already closed.
      window.location.reload()
      return
    }
    setTimeout(connectWs, retryMs)       // 0.5 s, then doubling up to 3 s
    retryMs = Math.min(retryMs * 2, 3000)
  }
  ws.onerror = (e) => {
    setConnected(false)
    console.error('WebSocket error:', e)
  }
}

// `extra` is a list of reasons (one per line), or a text: a traceback of an unexpected exception (its last line says
// what happened) or a short reason
function errorMessage(error, extra) {
  if (Array.isArray(extra)) {
    const reasons = extra.map(String).filter(Boolean)
    if (reasons.length) return reasons.join('\n')
    return String(error)
  }
  const detail = extra ? String(extra).trim().split('\n').at(-1) : ''
  return detail && detail !== error ? `${error}: ${detail}` : String(error)
}

onMounted(() => {
  loadSchema()
  connectWs()
})

onUnmounted(() => {
  mediaQuery.removeEventListener('change', handleSystemThemeChange)
  if (ws) ws.close()
})

</script>


<style scoped>
/* one line per reason (the server sends a list of reasons as `extra`) */
.error-snack-text {
  white-space: pre-line;
}
</style>

<style>
/* Touch screens: controls at least 40 px, text at least 12 px (Vuetify's dense sizes are 28-36 px and 8.75-10.5 px) */
@media (pointer: coarse) {
  .v-btn { min-height: 40px; }
  .v-btn--icon { min-width: 40px !important; }
  .v-selection-control .v-selection-control__input { min-width: 40px; min-height: 40px; }
  .text-caption, .v-chip, .v-btn--size-small, .v-btn--size-x-small { font-size: 12px !important; }
}
</style>
