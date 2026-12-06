<template>
  <div class="d-flex flex-column align-center">

    <!-- Hostname -->
    <v-card class="ma-4" max-width="1000" style="width: calc(100% - 32px)" title="Hostname">
      <v-card-text>
        <v-row align="center">
          <v-col cols="6">
            <v-text-field
              v-model="hostname"
              label="Hostname"
              variant="outlined"
              density="compact"
              hide-details
            ></v-text-field>
          </v-col>
          <v-col cols="auto">
            <v-btn
              @click="applyHostname"
              :disabled="!isHostnameChanged"
              color="primary"
              variant="text"
            >Apply</v-btn>
          </v-col>
        </v-row>
      </v-card-text>
    </v-card>

    <!-- Network configuration tabs -->
    <v-card class="ma-4 mt-0" max-width="1000" style="width: calc(100% - 32px)">
      <v-card-title class="d-flex align-center">
        Network
        <v-spacer></v-spacer>
        <!-- WiFi toggle -->
        <v-switch
          v-if="has_wireless"
          v-model="is_wireless_enabled"
          @update:model-value="toggleWifi"
          color="primary"
          hide-details
          density="compact"
          :label="'Wireless ' + (is_wireless_enabled ? 'on' : 'off')"
          class="mr-4"
        ></v-switch>
      </v-card-title>

      <v-tabs v-model="activeTab" color="primary">
        <v-tab value="overview">Overview</v-tab>
        <v-tab value="connections">Saved Connections</v-tab>
        <v-tab value="wifi" v-if="has_wireless">WiFi</v-tab>
      </v-tabs>
      <v-divider></v-divider>

      <v-tabs-window v-model="activeTab">

        <!-- ── Overview tab ──────────────────────────────────────────── -->
        <v-tabs-window-item value="overview">
          <v-list lines="two">
            <template v-if="devices.length === 0">
              <v-list-item>
                <v-progress-circular indeterminate size="20" class="mr-2"></v-progress-circular>
                Loading devices…
              </v-list-item>
            </template>
            <v-list-item v-for="dev in devices" :key="dev.path" :class="{clickable: canConfigure(dev)}"
                         @click="canConfigure(dev) && openSettings(dev)">
              <template v-slot:prepend>
                <v-icon :icon="devTypeIcon(dev.type)" size="32" class="mr-2"></v-icon>
              </template>
              <v-list-item-title class="d-flex align-center flex-wrap ga-2">
                {{ dev.interface }}
                <v-chip :color="devStateColor(dev.state)" size="x-small" label class="flex-shrink-0">
                  {{ devStateName(dev.state) }}
                </v-chip>
              </v-list-item-title>
              <v-list-item-subtitle>
                <span v-if="dev.active_connection">{{ connLabel(dev.active_connection.id) }}</span>
                <span v-if="dev.ip4 && dev.ip4.addresses.length">
                  &nbsp;·&nbsp;
                  <span v-for="(a,i) in dev.ip4.addresses" :key="i">
                    {{ a.address }}/{{ a.prefix }}&nbsp;
                  </span>
                </span>
                <span v-if="dev.ip4 && dev.ip4.gateway">
                  &nbsp;GW {{ dev.ip4.gateway }}
                </span>
                <!-- One truth for "connected": the NetworkManager device state, the same one the chip shows. The
                     active connection is only extra detail (its name), it is never what decides this. -->
                <span v-else-if="dev.state !== 100" class="text-medium-emphasis">{{ devStateNote(dev.state) }}</span>
              </v-list-item-subtitle>
              <template v-slot:append>
                <v-btn
                  v-if="canConfigure(dev)"
                  icon="mdi-cog-outline" size="small" variant="text" title="Settings"
                  @click.stop="openSettings(dev)"
                ></v-btn>
                <v-btn
                  v-if="dev.active_connection && dev.type !== 32"
                  size="small" variant="text" color="error"
                  @click.stop="deactivateConn(dev.active_connection.path)"
                >Disconnect</v-btn>
                <v-btn
                  v-else-if="dev.state !== 100 && dev.type !== 32"
                  size="small" variant="text" color="primary"
                  @click.stop="openConnectionPicker(dev)"
                >Connect</v-btn>
              </template>
            </v-list-item>
          </v-list>
          <v-card-actions>
            <v-spacer></v-spacer>
            <v-btn variant="text" prepend-icon="mdi-refresh" @click="refreshDevices">Refresh</v-btn>
          </v-card-actions>
        </v-tabs-window-item>

        <!-- ── Saved Connections tab ─────────────────────────────────── -->
        <v-tabs-window-item value="connections">
          <v-list lines="one">
            <template v-if="connections.length === 0">
              <v-list-item class="text-medium-emphasis">No saved connections.</v-list-item>
            </template>
            <v-list-item v-for="conn in connections" :key="conn.path">
              <template v-slot:prepend>
                <v-icon :icon="connTypeIcon(conn.type)" class="mr-2"></v-icon>
              </template>
              <v-list-item-title class="d-flex align-center ga-2">
                {{ connLabel(conn.id) }}
                <v-chip v-if="isActive(conn.uuid)" color="success" size="x-small" label>Active</v-chip>
              </v-list-item-title>
              <v-list-item-subtitle>{{ conn.type }}</v-list-item-subtitle>
              <template v-slot:append>
                <v-btn
                  v-if="!isActive(conn.uuid)"
                  icon="mdi-play-circle-outline"
                  variant="text"
                  size="small"
                  color="primary"
                  title="Activate"
                  @click="activateConn(conn.path)"
                ></v-btn>
                <v-btn
                  v-else
                  icon="mdi-stop-circle-outline"
                  variant="text"
                  size="small"
                  color="warning"
                  title="Deactivate"
                  @click="deactivateByUuid(conn.uuid)"
                ></v-btn>
                <v-btn
                  icon="mdi-pencil"
                  variant="text"
                  size="small"
                  :disabled="isDefaultProfile(conn)"
                  title="Edit"
                  @click="openEditor(conn)"
                ></v-btn>
                <v-btn
                  icon="mdi-delete"
                  variant="text"
                  size="small"
                  color="error"
                  :disabled="isDefaultProfile(conn)"
                  title="Delete"
                  @click="confirmDelete(conn)"
                ></v-btn>
              </template>
            </v-list-item>
          </v-list>
          <v-card-actions>
            <v-spacer></v-spacer>
            <v-btn variant="text" prepend-icon="mdi-refresh" @click="refreshConnections">Refresh</v-btn>
          </v-card-actions>
        </v-tabs-window-item>

        <!-- ── WiFi tab ──────────────────────────────────────────────── -->
        <v-tabs-window-item value="wifi" v-if="has_wireless">
          <v-progress-linear v-if="scanningWifi" indeterminate color="primary"></v-progress-linear>
          <div v-if="!is_wireless_enabled" class="d-flex align-center justify-center pa-8 text-medium-emphasis">
            Wireless is disabled.
          </div>
          <div v-else-if="wifiGroups.length === 0 && !scanningWifi"
               class="d-flex align-center justify-center pa-8 text-medium-emphasis">
            No networks found. Try scanning.
          </div>
          <v-list v-else lines="one">
            <v-list-item v-for="net in wifiGroups" :key="net.ssid">
              <template v-slot:prepend>
                <v-icon :icon="getSignalIcon(net.strength, net.flags)" class="mr-2"></v-icon>
              </template>
              <v-list-item-title class="d-flex align-center ga-2">
                {{ net.ssid }}
                <v-chip size="x-small" label>{{ getBand(net.frequency) }}</v-chip>
                <!-- noinspection JSBitwiseOperatorUsage -->
                <v-icon v-if="net.flags & 1" icon="mdi-lock" size="small" color="grey"></v-icon>
              </v-list-item-title>
              <v-list-item-subtitle>{{ net.count > 1 ? net.count + ' access points, the strongest is used' : net.hw_address }}</v-list-item-subtitle>
              <template v-slot:append>
                <v-btn
                  size="small"
                  variant="tonal"
                  color="primary"
                  @click="openWifiConnect(net)"
                >Connect</v-btn>
              </template>
            </v-list-item>
          </v-list>
          <v-card-actions>
            <v-spacer></v-spacer>
            <v-btn variant="text" prepend-icon="mdi-magnify" :loading="scanningWifi" @click="scanWifi">
              Scan
            </v-btn>
          </v-card-actions>
        </v-tabs-window-item>
      </v-tabs-window>
    </v-card>

    <!-- ── Connection editor dialog ────────────────────────────────────── -->
    <v-dialog v-model="editorOpen" max-width="540" scrollable>
      <v-card :title="editorConn ? 'Edit Connection – ' + editorConn.id : 'Edit Connection'">
        <v-divider></v-divider>
        <v-card-text>
          <v-text-field
            v-model="editorForm.id"
            label="Connection name"
            variant="outlined"
            density="compact"
            class="mb-3"
          ></v-text-field>
          <v-checkbox
            v-model="editorForm.autoconnect"
            label="Connect automatically"
            density="compact"
            hide-details
            class="mb-3"
          ></v-checkbox>

          <!-- WiFi-specific fields -->
          <template v-if="editorConn && editorConn.type === '802-11-wireless'">
            <v-text-field
              v-model="editorForm.ssid"
              label="SSID"
              variant="outlined"
              density="compact"
              class="mb-3"
            ></v-text-field>
            <v-alert v-if="editorForm.lockedTo" type="warning" variant="tonal" density="compact" class="mb-3">
              Tied to one access point ({{ editorForm.lockedTo }}): the node never moves to a stronger one of the same network.
              <v-switch v-model="editorForm.unlock" color="primary" density="compact" hide-details label="Use the strongest access point"></v-switch>
            </v-alert>
            <v-text-field
              v-model="editorForm.password"
              label="Password (leave empty to keep current)"
              variant="outlined"
              density="compact"
              type="password"
              class="mb-3"
            ></v-text-field>
          </template>

          <!-- IP settings -->
          <div class="text-subtitle-2 mb-2">IPv4</div>
          <v-select
            v-model="editorForm.ip_method"
            :items="[{title:'Automatic (DHCP)', value:'auto'},{title:'Manual (Static)', value:'manual'},{title:'Link-local only', value:'link-local'},{title:'Disabled',value:'disabled'}]"
            label="Method"
            variant="outlined"
            density="compact"
            class="mb-3"
          ></v-select>
          <template v-if="editorForm.ip_method === 'manual'">
            <v-row dense>
              <v-col cols="8">
                <v-text-field
                  v-model="editorForm.ip_address"
                  label="IP Address"
                  variant="outlined"
                  density="compact"
                  placeholder="192.168.1.100"
                ></v-text-field>
              </v-col>
              <v-col cols="4">
                <v-text-field
                  v-model.number="editorForm.prefix_len"
                  label="Prefix"
                  variant="outlined"
                  density="compact"
                  type="number"
                  min="1"
                  max="32"
                ></v-text-field>
              </v-col>
            </v-row>
            <v-text-field
              v-model="editorForm.gateway"
              label="Gateway"
              variant="outlined"
              density="compact"
              placeholder="192.168.1.1"
              class="mb-2"
            ></v-text-field>
            <v-combobox
              v-model="editorForm.dns"
              label="DNS servers"
              variant="outlined"
              density="compact"
              multiple
              chips
              closable-chips
              placeholder="8.8.8.8"
              hint="Press Enter to add"
              persistent-hint
            ></v-combobox>
          </template>
        </v-card-text>
        <v-divider></v-divider>
        <v-card-actions>
          <v-spacer></v-spacer>
          <v-btn @click="editorOpen = false">Cancel</v-btn>
          <v-btn color="primary" :loading="editorSaving" @click="saveEditor">Save</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- ── WiFi connect dialog ──────────────────────────────────────────── -->
    <v-dialog v-model="wifiDialogOpen" max-width="480" scrollable>
      <v-card :title="'Connect to ' + wifiForm.ssid">
        <v-divider></v-divider>
        <v-card-text>
          <v-text-field
            v-if="wifiForm.secured"
            v-model="wifiForm.password"
            label="Password"
            variant="outlined"
            density="compact"
            type="password"
            autofocus
            class="mb-3"
            @keyup.enter="connectWifi"
          ></v-text-field>
          <v-select
            v-model="wifiForm.device"
            :items="wifiDevices"
            item-title="interface"
            item-value="interface"
            label="Device"
            variant="outlined"
            density="compact"
            class="mb-3"
          ></v-select>

          <v-switch
            v-if="wifiForm.count > 1"
            v-model="wifiForm.lockToAp"
            color="primary"
            density="compact"
            hide-details
            class="mb-2"
            :label="'Only use this access point (' + wifiForm.apAddress + ')'"
          ></v-switch>
          <div v-if="wifiForm.lockToAp" class="text-caption text-medium-emphasis mb-3">The node will not move to a stronger access point of the same network.</div>

          <v-expand-transition>
            <div>
              <v-btn
                variant="text"
                size="small"
                prepend-icon="mdi-chevron-down"
                @click="wifiAdvanced = !wifiAdvanced"
                class="mb-2"
              >Advanced IP settings</v-btn>
              <div v-if="wifiAdvanced">
                <v-select
                  v-model="wifiForm.ip_method"
                  :items="[{title:'Automatic (DHCP)', value:'auto'},{title:'Manual (Static)', value:'manual'}]"
                  label="IPv4 Method"
                  variant="outlined"
                  density="compact"
                  class="mb-3"
                ></v-select>
                <template v-if="wifiForm.ip_method === 'manual'">
                  <v-row dense>
                    <v-col cols="8">
                      <v-text-field
                        v-model="wifiForm.ip_address"
                        label="IP Address"
                        variant="outlined"
                        density="compact"
                        placeholder="192.168.1.100"
                      ></v-text-field>
                    </v-col>
                    <v-col cols="4">
                      <v-text-field
                        v-model.number="wifiForm.prefix_len"
                        label="Prefix"
                        variant="outlined"
                        density="compact"
                        type="number"
                        min="1"
                        max="32"
                      ></v-text-field>
                    </v-col>
                  </v-row>
                  <v-text-field
                    v-model="wifiForm.gateway"
                    label="Gateway"
                    variant="outlined"
                    density="compact"
                    placeholder="192.168.1.1"
                    class="mb-2"
                  ></v-text-field>
                  <v-combobox
                    v-model="wifiForm.dns"
                    label="DNS servers"
                    variant="outlined"
                    density="compact"
                    multiple
                    chips
                    closable-chips
                    placeholder="8.8.8.8"
                  ></v-combobox>
                </template>
              </div>
            </div>
          </v-expand-transition>
        </v-card-text>
        <v-divider></v-divider>
        <v-card-actions>
          <v-spacer></v-spacer>
          <v-btn @click="wifiDialogOpen = false">Cancel</v-btn>
          <v-btn color="primary" :loading="wifiConnecting" @click="connectWifi">Connect</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- ── Device connection picker dialog ─────────────────────────────── -->
    <v-dialog v-model="connPickerOpen" max-width="400">
      <v-card :title="'Connect ' + (connPickerDev ? connPickerDev.interface : '') + ' to…'">
        <v-list lines="one">
          <v-list-item
            v-for="conn in compatibleConnections"
            :key="conn.path"
            :title="connLabel(conn.id)"
            :subtitle="conn.type"
            @click="activateOnDev(conn.path, connPickerDev.path)"
          >
            <template v-slot:prepend>
              <v-icon :icon="connTypeIcon(conn.type)"></v-icon>
            </template>
          </v-list-item>
          <v-list-item v-if="compatibleConnections.length === 0" class="text-medium-emphasis">
            No compatible profiles found.
          </v-list-item>
        </v-list>
        <v-card-actions>
          <v-spacer></v-spacer>
          <v-btn @click="connPickerOpen = false">Cancel</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- ── Delete confirmation ─────────────────────────────────────────── -->
    <v-dialog v-model="deleteDialogOpen" max-width="420">
      <v-card title="Delete connection">
        <v-card-text>
          Delete <strong>{{ connToDelete ? connToDelete.id : '' }}</strong>? This cannot be undone.
        </v-card-text>
        <v-card-actions>
          <v-spacer></v-spacer>
          <v-btn @click="deleteDialogOpen = false">Cancel</v-btn>
          <v-btn color="error" @click="doDelete">Delete</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- ── Settings of a wired interface ──────────────────────────────── -->
    <v-dialog v-model="ifaceOpen" max-width="480">
      <v-card :title="ifaceDev ? ifaceDev.interface : ''">
        <v-card-text>
          <v-btn-toggle v-model="ifaceForm.method" mandatory divided density="comfortable" variant="outlined" color="primary"
                        class="d-flex mb-4">
            <v-btn value="auto" class="flex-grow-1">Automatic</v-btn>
            <v-btn value="manual" class="flex-grow-1">Manual</v-btn>
          </v-btn-toggle>
          <template v-if="ifaceForm.method === 'manual'">
            <v-row dense>
              <v-col cols="8">
                <v-text-field v-model="ifaceForm.ip_address" label="IP address" variant="outlined" density="compact"
                              placeholder="192.168.1.100" autocomplete="off"></v-text-field>
              </v-col>
              <v-col cols="4">
                <v-text-field v-model.number="ifaceForm.prefix_len" label="Prefix" variant="outlined" density="compact"
                              type="number" min="1" max="32"></v-text-field>
              </v-col>
            </v-row>
            <v-text-field v-model="ifaceForm.gateway" label="Gateway" variant="outlined" density="compact"
                          placeholder="192.168.1.1" autocomplete="off" class="mb-2"></v-text-field>
            <v-combobox v-model="ifaceForm.dns" label="DNS servers" variant="outlined" density="compact" multiple chips
                        closable-chips placeholder="8.8.8.8" hint="Press Enter to add" persistent-hint></v-combobox>
          </template>
        </v-card-text>
        <v-divider></v-divider>
        <v-card-actions>
          <v-spacer></v-spacer>
          <v-btn @click="ifaceOpen = false">Cancel</v-btn>
          <v-btn color="primary" :loading="ifaceSaving" @click="saveInterface">Save</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- ── New address ─────────────────────────────────────────────────── -->
    <v-dialog v-model="newAddrOpen" max-width="460">
      <v-card title="Address changed">
        <v-card-text>
          <strong>{{ newAddrConn }}</strong> now uses <strong>{{ newAddr }}</strong>. This page is still on
          {{ currentHost }}: if that was the address being changed it will stop answering.
        </v-card-text>
        <v-card-actions>
          <v-spacer></v-spacer>
          <v-btn @click="newAddrOpen = false">Stay here</v-btn>
          <v-btn color="primary" :href="newAddrUrl">Open {{ newAddr }}</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

  </div>
</template>

<script setup>
import {api} from '@/api'
import { ref, computed, reactive, onMounted, onBeforeUnmount, onUnmounted, watch } from 'vue'

// The failure of a command arrives as a window event (base.vue shows the message); this runs `callback` for the target's failures
function onApiError(target, callback) {
  const listener = e => { if (e.detail.target === target) callback(e.detail) }
  window.addEventListener('unitotem:api-error', listener)
  onUnmounted(() => window.removeEventListener('unitotem:api-error', listener))
}

// ── state ──────────────────────────────────────────────────────────────────

const hostname       = ref('')
const originalHostname = ref('')
const isHostnameChanged = computed(() => hostname.value !== originalHostname.value)

const activeTab      = ref('overview')
const devices        = ref([])
const connections    = ref([])
const activeConns    = ref([])

// WiFi
const has_wireless       = ref(false)
const is_wireless_enabled = ref(false)
const default_wireless_device = ref(null)
const wifiNetworks       = ref([])
// One row per network name: the same network seen from several access points is one network, and the profile must not be tied to one of them
const wifiGroups = computed(() => {
  const best = new Map()
  for (const n of wifiNetworks.value) {
    const seen = best.get(n.ssid)
    if (!seen) best.set(n.ssid, {...n, count: 1})
    else { seen.count++; if (n.strength > seen.strength) Object.assign(seen, n, {count: seen.count}) }
  }
  return [...best.values()]
})
const scanningWifi       = ref(false)

// Editor dialog
const editorOpen    = ref(false)
const editorConn    = ref(null)   // the connection metadata (id, type, path)
const editorSaving  = ref(false)
const editorForm    = reactive({
  id: '', autoconnect: true, ssid: '', password: '', lockedTo: '', unlock: false,
  ip_method: 'auto', ip_address: '', prefix_len: 24, gateway: '', dns: [],
})

// Settings of a wired interface: its own profile (created on the first save), the default profile stays as it is
const ifaceOpen   = ref(false)
const ifaceDev    = ref(null)
const ifaceSaving = ref(false)
const ifaceForm   = reactive({method: 'auto', ip_address: '', prefix_len: 24, gateway: '', dns: []})

// WiFi connect dialog
const wifiDialogOpen = ref(false)
const wifiConnecting = ref(false)
const wifiAdvanced   = ref(false)
const wifiForm       = reactive({
  ssid: '', password: '', secured: false, bssid: null, lockToAp: false, apAddress: '', count: 1,
  device: null, ip_method: 'auto', ip_address: '', prefix_len: 24, gateway: '', dns: [],
})

// Connection picker (for "Connect" button on overview)
const connPickerOpen = ref(false)
const connPickerDev  = ref(null)
const compatibleConnections = computed(() => {
  if (!connPickerDev.value) return []
  const devType = connPickerDev.value.type
  return connections.value.filter(c => {
    if (devType === 2) return c.type === '802-11-wireless' || c.type === '802-11-wireless-security'
    if (devType === 1) return c.type === '802-3-ethernet'
    return true
  })
})

// Delete
const newAddrOpen = ref(false)
const newAddr = ref('')
const newAddrConn = ref('')
const currentHost = window.location.hostname
const newAddrUrl = computed(() => `${window.location.protocol}//${newAddr.value}${window.location.port ? ':' + window.location.port : ''}/settings/network`)
// Set by saveEditor when a static address of an active connection was saved: applied and offered once the save is answered
let pendingAddr = null
let pendingIface = null
const deleteDialogOpen = ref(false)
const connToDelete = ref(null)

// Convenience
const wifiDevices = computed(() => devices.value.filter(d => d.type === 2))

// ── WS setup ───────────────────────────────────────────────────────────────

api.Settings.Network.hostname.on(data => {
  hostname.value = data.hostname
  originalHostname.value = data.hostname
}, {init: true})

api.Settings.Network.devices.on(data => {
  if (data.devices !== undefined) devices.value = data.devices
}, {init: true})

api.Settings.Network.connections.on(data => {
  if (data.connections !== undefined) connections.value = data.connections
}, {init: true})

// Saving a profile answers on the edit target with the refreshed list, which is also what closes the editor
api.Settings.Network.edit_connection.on(data => {
  if (data.connections !== undefined) connections.value = data.connections
  if (editorSaving.value && data.connections !== undefined) {
    editorSaving.value = false
    editorOpen.value = false
    if (pendingAddr) {
      const p = pendingAddr
      pendingAddr = null
      // a saved profile does nothing until it is activated again
      activateConn(p.path)
      if (p.address !== currentHost) {
        newAddr.value = p.address
        newAddrConn.value = p.id
        newAddrOpen.value = true
      }
    }
  }
})
onApiError('Settings/Network/edit_connection', () => {
  editorSaving.value = false
  pendingAddr = null
})

// What the dialog starts from: the interface's own profile, or automatic
api.Settings.Network.interface_config.on(data => {
  if (data.config && ifaceOpen.value && ifaceDev.value && data.interface === ifaceDev.value.interface) {
    const c = data.config
    Object.assign(ifaceForm, {method: c.method || 'auto', ip_address: c.address || '', prefix_len: c.prefix || 24,
                              gateway: c.gateway || '', dns: c.dns || []})
  }
})
// The save is done when its own target answers (the lists were pushed before): the dialog closes
api.Settings.Network.configure_interface.on(data => {
  if (data.configured && ifaceSaving.value) {
    ifaceSaving.value = false
    ifaceOpen.value = false
    if (pendingIface) {
      const p = pendingIface
      pendingIface = null
      if (p.address !== currentHost) {
        newAddr.value = p.address
        newAddrConn.value = p.id
        newAddrOpen.value = true
      }
    }
  }
})
onApiError('Settings/Network/configure_interface', () => {
  ifaceSaving.value = false
  pendingIface = null
})

// Deleting answers on its own target too
api.Settings.Network.delete_connection.on(data => {
  if (data.connections !== undefined) connections.value = data.connections
})

api.Settings.Network.connection_details.on(data => {
  if (data.details && editorOpen.value) {
    const d = data.details
    const ipv4 = d.ipv4 || {}
    editorForm.ip_method = ipv4.method || 'auto'
    if (Array.isArray(ipv4['address-data']) && ipv4['address-data'].length) {
      editorForm.ip_address = ipv4['address-data'][0].address || ''
      editorForm.prefix_len = ipv4['address-data'][0].prefix || 24
    }
    editorForm.gateway = ipv4.gateway || ''
    editorForm.dns     = ipv4['dns-data'] || []
    const wifi = d['802-11-wireless']
    editorForm.lockedTo = ''
    editorForm.unlock = false
    if (wifi && wifi.bssid) {
      const raw = typeof wifi.bssid === 'string' ? wifi.bssid : [...Uint8Array.from(wifi.bssid)].map(b => b.toString(16).padStart(2, '0')).join(':')
      editorForm.lockedTo = raw.toUpperCase()
    }
    if (wifi && wifi.ssid) {
      editorForm.ssid = typeof wifi.ssid === 'string'
        ? wifi.ssid
        : new TextDecoder().decode(Uint8Array.from(wifi.ssid))
    }
  }
})

api.Settings.Network.active_connections.on(data => {
  if (data.active !== undefined) activeConns.value = data.active
}, {init: true})

// activate / deactivate / connect_wifi refresh devices and active_connections, which are listened to above
api.Settings.Network.connect_wifi.on(data => {
  if (data.connected_uuid !== undefined) {
    wifiConnecting.value = false
    wifiDialogOpen.value = false
    // refresh connections so the new profile appears
    api.Settings.Network.connections()
  }
})
onApiError('Settings/Network/connect_wifi', () => { wifiConnecting.value = false })

api.Settings.Network.has_wireless.on(data => {
  has_wireless.value = data.wireless
  if (data.wireless) {
    api.Settings.Network.wireless_enabled()
    api.Settings.Network.default_wlan_device()
  }
}, {init: true})

api.Settings.Network.wireless_enabled.on(data => {
  is_wireless_enabled.value = data.enabled
})

api.Settings.Network.default_wlan_device.on(data => {
  default_wireless_device.value = data.device
  if (!wifiForm.device) wifiForm.device = data.device
})

api.Settings.Network.wireless_networks.on(data => {
  wifiNetworks.value = data.wifis ?? []
  scanningWifi.value = false
})
onApiError('Settings/Network/wireless_networks', () => { scanningWifi.value = false })

// ── actions ────────────────────────────────────────────────────────────────

const applyHostname = () => {
  api.Settings.Network.set_hostname({ hostname: hostname.value })
}

const refreshDevices = () => {
  api.Settings.Network.devices()
  api.Settings.Network.active_connections()
}

const refreshConnections = () => {
  api.Settings.Network.connections()
  api.Settings.Network.active_connections()
}

const isActive = (uuid) => activeConns.value.some(a => a.uuid === uuid)

const deactivateConn = (activePath) => {
  api.Settings.Network.deactivate_connection({ active_path: activePath })
}

const deactivateByUuid = (uuid) => {
  const ac = activeConns.value.find(a => a.uuid === uuid)
  if (ac) deactivateConn(ac.path)
}

const activateConn = (connPath) => {
  // Pick first matching device (user can use connection picker for more control)
  const conn = connections.value.find(c => c.path === connPath)
  if (!conn) return
  // Find a suitable device
  let devPath = '/'
  if (conn.type === '802-11-wireless') {
    const d = devices.value.find(d => d.type === 2)
    if (d) devPath = d.path
  } else if (conn.type === '802-3-ethernet') {
    const d = devices.value.find(d => d.type === 1)
    if (d) devPath = d.path
  }
  api.Settings.Network.activate_connection({ conn_path: connPath, dev_path: devPath })
}

const activateOnDev = (connPath, devPath) => {
  connPickerOpen.value = false
  api.Settings.Network.activate_connection({ conn_path: connPath, dev_path: devPath })
}

const openConnectionPicker = (dev) => {
  connPickerDev.value = dev
  connPickerOpen.value = true
}

// ── settings of an interface ───────────────────────────────────────────────

// The image's default profile has a name for the machine; the page calls it what it does
const DEFAULT_PROFILE = 'unitotem-fallback'
const connLabel = (id) => id === DEFAULT_PROFILE ? 'Automatic (default)' : id
const isDefaultProfile = (conn) => conn.id === DEFAULT_PROFILE

// A wired interface is configured here; a Wi-Fi one through the profile it is connected with
const canConfigure = (dev) => dev.type === 1 || (dev.type === 2 && !!savedOf(dev))
const savedOf = (dev) => dev.active_connection ? connections.value.find(c => c.uuid === dev.active_connection.uuid) : null

const openSettings = (dev) => {
  if (dev.type === 2) {
    const conn = savedOf(dev)
    if (conn && !isDefaultProfile(conn)) openEditor(conn)
    return
  }
  ifaceDev.value = dev
  Object.assign(ifaceForm, {method: 'auto', ip_address: '', prefix_len: 24, gateway: '', dns: []})
  ifaceOpen.value = true
  api.Settings.Network.interface_config({ interface: dev.interface })
}

const saveInterface = () => {
  if (!ifaceDev.value) return
  const manual = ifaceForm.method === 'manual'
  ifaceSaving.value = true
  // an address that changes under the page needs the way to the new one
  pendingIface = (manual && ifaceForm.ip_address && ifaceDev.value.state === 100)
    ? { address: ifaceForm.ip_address.trim(), id: ifaceDev.value.interface } : null
  api.Settings.Network.configure_interface({
    interface : ifaceDev.value.interface,
    ip_method : ifaceForm.method,
    ip_address: manual ? (ifaceForm.ip_address || null) : null,
    prefix_len: ifaceForm.prefix_len,
    gateway   : manual ? (ifaceForm.gateway || null) : null,
    dns       : manual ? ifaceForm.dns : [],
  })
}

// ── editor ─────────────────────────────────────────────────────────────────

const openEditor = (conn) => {
  editorConn.value = conn
  // Reset form then fill from what we know
  Object.assign(editorForm, {
    id: conn.id, autoconnect: conn.autoconnect,
    ssid: '', password: '', lockedTo: '', unlock: false,
    ip_method: 'auto', ip_address: '', prefix_len: 24, gateway: '', dns: [],
  })
  // Fetch full details to populate IP fields
  api.Settings.Network.connection_details({ path: conn.path })
  editorOpen.value = true
}

const saveEditor = () => {
  if (!editorConn.value) return
  editorSaving.value = true
  pendingAddr = (editorForm.ip_method === 'manual' && editorForm.ip_address && isActive(editorConn.value.uuid))
    ? { path: editorConn.value.path, address: editorForm.ip_address.trim(), id: editorForm.id } : null
  api.Settings.Network.edit_connection({
    conn_path   : editorConn.value.path,
    conn_id     : editorForm.id,
    autoconnect : editorForm.autoconnect,
    ip_method   : editorForm.ip_method,
    ip_address  : editorForm.ip_address || null,
    prefix_len  : editorForm.prefix_len,
    gateway     : editorForm.gateway || null,
    dns         : editorForm.dns,
    ssid        : editorForm.ssid || null,
    password    : editorForm.password || null,
    unlock_bssid: !!editorForm.unlock,
  })
}

// ── delete ─────────────────────────────────────────────────────────────────

const confirmDelete = (conn) => {
  connToDelete.value = conn
  deleteDialogOpen.value = true
}

const doDelete = () => {
  if (!connToDelete.value) return
  api.Settings.Network.delete_connection({ conn_path: connToDelete.value.path })
  deleteDialogOpen.value = false
  connToDelete.value = null
}

// ── WiFi ───────────────────────────────────────────────────────────────────

const toggleWifi = (val) => {
  api.Settings.Network.set_wireless_enabled({ enabled: val })
}

const scanWifi = () => {
  scanningWifi.value = true
  api.Settings.Network.wireless_networks()
}

const openWifiConnect = (net) => {
  // noinspection JSBitwiseOperatorUsage
  const secured = (net.flags & 1) !== 0
  Object.assign(wifiForm, {
    ssid: net.ssid, password: '', secured,
    bssid: null, lockToAp: false, apAddress: net.hw_address, count: net.count,
    device: default_wireless_device.value || (wifiDevices.value[0]?.interface ?? null),
    ip_method: 'auto', ip_address: '', prefix_len: 24, gateway: '', dns: [],
  })
  wifiAdvanced.value = false
  wifiDialogOpen.value = true
}

const connectWifi = () => {
  if (!wifiForm.ssid) return
  wifiConnecting.value = true
  api.Settings.Network.connect_wifi({
    ssid      : wifiForm.ssid,
    device    : wifiForm.device,
    password  : wifiForm.password || null,
    bssid     : wifiForm.lockToAp ? wifiForm.apAddress : null,
    ip_method : wifiForm.ip_method,
    ip_address: wifiForm.ip_method === 'manual' ? (wifiForm.ip_address || null) : null,
    prefix_len: wifiForm.prefix_len,
    gateway   : wifiForm.ip_method === 'manual' ? (wifiForm.gateway || null) : null,
    dns       : wifiForm.ip_method === 'manual' ? wifiForm.dns : null,
  })
}

// auto-scan when entering the WiFi tab
watch(activeTab, (val) => {
  if (val === 'wifi' && is_wireless_enabled.value) scanWifi()
})

// ── display helpers ────────────────────────────────────────────────────────

const devTypeIcon = (type) => {
  if (type === 2) return 'mdi-wifi'
  if (type === 1) return 'mdi-ethernet'
  return 'mdi-network-outline'
}

const connTypeIcon = (type) => {
  if (type === '802-11-wireless') return 'mdi-wifi'
  if (type === '802-3-ethernet') return 'mdi-ethernet'
  return 'mdi-network-outline'
}

// NM_DEVICE_STATE values
const devStateName = (state) => {
  if (state === 100) return 'Connected'
  if (state === 30)  return 'Disconnected'
  if (state === 20)  return 'Unavailable'
  if (state === 10)  return 'Unmanaged'
  if (state === 120) return 'Failed'
  if (state >= 40 && state < 100) return 'Connecting…'
  return 'Unknown'
}

// What the row says under the name when the device is not connected, from the same state as the chip
const devStateNote = (state) => {
  if (state === 20) return 'Not available (no cable or radio off)'
  if (state === 10) return 'Not managed by NetworkManager'
  if (state === 120) return 'Connection failed'
  if (state >= 40 && state < 100) return 'Connecting…'
  return 'Not connected'
}

const devStateColor = (state) => {
  if (state === 100) return 'success'
  if (state === 120) return 'error'
  if (state >= 40 && state < 100) return 'warning'
  return 'default'
}

const getSignalIcon = (strength, flags) => {
  let icon = 'mdi-wifi-strength-'
  if (strength > 75) icon += '4'
  else if (strength > 50) icon += '3'
  else if (strength > 25) icon += '2'
  else icon += '1'
  // noinspection JSBitwiseOperatorUsage
  if (flags & 1) icon += '-lock'
  return icon
}

const getBand = (frequency) => {
  if (frequency >= 5925) return '6 GHz'
  if (frequency >= 5000) return '5 GHz'
  if (frequency >= 2400) return '2.4 GHz'
  return `${frequency} MHz`
}

</script>

<style scoped>
/* a row that opens the settings of its interface */
.clickable { cursor: pointer; }
.clickable:hover { background: rgba(var(--v-theme-on-surface), 0.06); }
/* Phone: the settings and connect buttons stack, so the name and state chip keep the width */
@media (max-width: 599.98px) {
  :deep(.v-list-item__append) { flex-direction: column; align-items: flex-end; }
}
</style>
