<template>
  <v-container fluid>
    <v-row align="start">
      <!-- Playlist -->
      <v-col cols="12" md="8">
        <v-card ref="playlistCard" class="playlist-card" :class="{'file-drag-over': fileDrag.over}" data-test="playlist-card">
          <v-card-title class="d-flex align-center playlist-head">
            <v-tabs v-model="selectedPlaylist" color="primary" show-arrows class="playlist-tabs">
              <v-tab v-for="playlist in playlists" :key="playlist.playlist_id" :value="playlist.playlist_id"
                     :text="playlist.name"></v-tab>
            </v-tabs>
            <v-btn icon="mdi-plus" title="New playlist" variant="text" density="compact"
                   @click="openNewPlaylistDialog"></v-btn>
            <v-spacer class="playlist-spacer"></v-spacer>
            <div class="d-flex align-center">
              <v-btn icon="mdi-cog" title="Settings" variant="text" density="compact" class="mr-4" @click="openSettings"></v-btn>
              <v-btn icon="mdi-arrow-left" title="Previous" @click="back" variant="text" density="compact"></v-btn>
              <v-btn icon title="Reload the page on screen" data-test="reload-page" @click="reload" variant="text" density="compact"
                     :disabled="!canReload">
                <v-icon :class="{ 'rotating': isReloading }">mdi-reload</v-icon>
              </v-btn>
              <v-btn icon="mdi-arrow-right" title="Next" @click="next" variant="text" density="compact"></v-btn>
              <v-btn color="blue" prepend-icon="mdi-link-plus" class="ml-4" @click="openAddUrlDialog">
                Add URL
              </v-btn>
            </div>
          </v-card-title>
          <v-divider></v-divider>

          <v-list density="compact" lines="three" class="playlist-list" data-test="playlist-list">
            <draggable v-model="playlistItems" item-key="uuid" handle=".mdi-drag-horizontal" :force-fallback="coarse" @update="onDraggableUpdate">
              <template #item="{ element: item, index }">
                <v-list-item @mouseenter="hoveredRow = item.uuid" @mouseleave="hoveredRow = null"
                             :class="{ 'active-item': current_asset && item.uuid === current_asset.uuid,
                                       'drop-before': fileDrag.over && fileDrag.index === index,
                                       'drop-after': fileDrag.over && fileDrag.index === playlistItems.length && index === playlistItems.length - 1 }">
                  <!-- Row icon -->
                  <template v-slot:prepend>
                    <v-icon v-if="coarse || hoveredRow === item.uuid">mdi-drag-horizontal</v-icon>
                    <v-icon v-else-if="item.media_type === 1">mdi-image</v-icon>
                    <v-icon v-else-if="item.media_type === 2">mdi-video</v-icon>
                    <v-icon v-else-if="item.media_type === 3">mdi-music</v-icon>
                    <v-icon v-else-if="item.url.startsWith('file:')">mdi-file</v-icon>
                    <v-icon v-else>mdi-link</v-icon>
                  </template>

                  <!-- Row info -->
                  <template v-slot:title>
                    <div class="text-truncate font-weight-medium">{{ item.name || item.url }}</div>
                  </template>
                  <template v-slot:subtitle>
                    <span class="text-truncate" v-if="item.name && (item.url!=='file:'+item.name)">{{ item.url }}</span>
                    <div class="mt-1">
                      <v-chip density="compact" size="default" color="green">Duration: {{ durationToText(item.duration) }}{{ item.pages > 1 ? ' per page' : '' }}</v-chip>
                      <v-chip density="compact" size="default" color="primary" v-if="item.pages > 1">{{ item.pages }} pages</v-chip>

                      <v-chip density="compact" size="default" color="primary" v-if="item.media_type === 1">Type: Image</v-chip>
                      <v-chip density="compact" size="default" color="primary" v-else-if="item.media_type === 2">Type: Video</v-chip>
                      <v-chip density="compact" size="default" color="primary" v-else-if="item.media_type === 3">Type: Audio</v-chip>
                      <v-chip density="compact" size="default" color="primary" v-else-if="item.url.startsWith('file:')">Type: File</v-chip>
                      <v-chip density="compact" size="default" color="primary" v-else>Type: URL</v-chip>

                      <v-chip density="compact" size="default" color="red" v-if="item.ena_date || item.dis_date"><v-icon>mdi-calendar-clock</v-icon></v-chip>
                    </div>
                  </template>

                  <!-- action buttons -->
                  <template v-slot:append>
                    <v-switch v-model="item.enabled" hide-details color="primary" density="compact"
                              @click="api.Scheduler.edit_asset({uuid: item.uuid, enabled: !item.enabled, playlist_id: selectedPlaylist})"></v-switch>
                    <v-menu>
                      <template v-slot:activator="{ props }">
                        <v-btn icon="mdi-dots-vertical" class="ms-2" variant="text" size="small" v-bind="props"></v-btn>
                      </template>
                      <v-list density="compact">
                        <v-list-item @click="preview(item)">
                          <template v-slot:prepend><v-icon>mdi-eye</v-icon></template>
                          <v-list-item-title>Preview</v-list-item-title>
                        </v-list-item>
                        <v-list-item @click="openEditDialog(item)">
                          <template v-slot:prepend><v-icon>mdi-pencil</v-icon></template>
                          <v-list-item-title>Edit</v-list-item-title>
                        </v-list-item>
                        <v-list-item @click="api.Scheduler.goto_asset({index: index, playlist_id: selectedPlaylist})">
                          <template v-slot:prepend><v-icon>mdi-login</v-icon></template>
                          <v-list-item-title>Play Now</v-list-item-title>
                        </v-list-item>
                        <v-list-item v-if="otherPlaylists.length" append-icon="mdi-menu-right">
                          <template v-slot:prepend><v-icon>mdi-content-copy</v-icon></template>
                          <v-list-item-title>Copy to</v-list-item-title>
                          <v-menu activator="parent" location="end" open-on-hover submenu>
                            <v-list density="compact">
                              <v-list-item v-for="p in otherPlaylists" :key="p.playlist_id" :title="p.name"
                                           @click="api.Scheduler.copy_assets({uuids: [item.uuid], playlist_id: selectedPlaylist, target_playlist_id: p.playlist_id})"></v-list-item>
                            </v-list>
                          </v-menu>
                        </v-list-item>
                        <v-list-item v-if="otherPlaylists.length" append-icon="mdi-menu-right">
                          <template v-slot:prepend><v-icon>mdi-file-move</v-icon></template>
                          <v-list-item-title>Move to</v-list-item-title>
                          <v-menu activator="parent" location="end" open-on-hover submenu>
                            <v-list density="compact">
                              <v-list-item v-for="p in otherPlaylists" :key="p.playlist_id" :title="p.name"
                                           @click="api.Scheduler.move_assets({uuids: [item.uuid], playlist_id: selectedPlaylist, target_playlist_id: p.playlist_id})"></v-list-item>
                            </v-list>
                          </v-menu>
                        </v-list-item>
                        <v-list-item @click="api.Scheduler.delete_asset({uuid: item.uuid, playlist_id: selectedPlaylist})">
                          <template v-slot:prepend><v-icon color="red">mdi-delete</v-icon></template>
                          <v-list-item-title class="text-red">Delete</v-list-item-title>
                        </v-list-item>
                      </v-list>
                    </v-menu>
                  </template>
                </v-list-item>
              </template>
            </draggable>
            <div v-if="fileDrag.over && !playlistItems.length" class="drop-empty" data-test="drop-empty">Add here</div>
          </v-list>
          <v-divider></v-divider>
          <v-card-subtitle class="my-1" v-if="current_asset">Current: {{current_asset.name || current_asset.url}}</v-card-subtitle>
        </v-card>
      </v-col>

      <!-- Files -->
      <v-col cols="12" md="4">
        <v-card class="files-card" :class="{'drop-files': osDrop}" data-test="files-card">
          <div v-if="osDrop" class="drop-files-note" data-test="drop-files-note"><v-icon size="large">mdi-upload</v-icon>Drop to upload</div>
          <v-card-title
            class="d-flex align-center transition-swing"
            :class="{ 'selected-title-bar': selectedFiles.length > 0 }"
          >
            <template v-if="selectedFiles.length === 0">
              <span>Files</span>
              <v-spacer></v-spacer>
              <v-btn color="green" variant="tonal" @click="triggerFileUpload" prepend-icon="mdi-upload">
                Upload
              </v-btn>
            </template>

            <template v-else>
              <span class="text-subtitle-1">{{ selectedFiles.length }} selected</span>
              <v-spacer></v-spacer>
              <v-btn icon="mdi-login" variant="tonal" color="blue" size="small" title="Add to Playlist" @click="addSelected"></v-btn>
              <v-btn icon="mdi-download" variant="text" size="small" title="Download" @click="downloadSelected"></v-btn>
              <v-btn icon="mdi-delete" color="red" variant="text" size="small" title="Delete" @click="deleteSelected"></v-btn>
              <v-divider vertical class="mx-2"></v-divider>
              <v-btn icon="mdi-select-all" variant="text" size="small" @click="selectAll" title="Select All"></v-btn>
              <v-btn icon="mdi-select-off" variant="text" size="small" @click="deselectAll" title="Deselect All"></v-btn>
            </template>

            <input
              type="file"
              ref="fileInput"
              hidden
              multiple
              @change="handleFileUpload"
            />
          </v-card-title>

          <v-divider></v-divider>

          <v-list density="compact" class="files-list">
            <v-list-item
              v-for="(file, filename) in mediaFiles"
              :key="filename"
              class="py-0 file-row"
              :class="{'file-dragged': fileDrag.active && fileDrag.names.includes(filename)}"
              :data-file="filename"
              @click="previewFile(filename, file)"
              @pointerdown="onFilePointerDown($event, filename)"
              :active="selectedFiles.includes(filename)"
            >
              <template v-slot:prepend>
                <v-icon class="file-handle" title="Drag to a playlist">mdi-drag-vertical</v-icon>
                <v-checkbox-btn :model-value="selectedFiles.includes(filename)" hide-details @click.stop="toggleSelection(filename)"></v-checkbox-btn>
              </template>
              <v-list-item-title>{{ file.filename }}</v-list-item-title>
              <v-list-item-subtitle>Duration: {{ file.duration }} | Size: {{ file.size }}</v-list-item-subtitle>
              <div v-if="usedIn[filename]" class="mt-1">
                <v-chip v-for="pid in usedIn[filename]" :key="pid" size="x-small" class="me-1" color="primary" variant="tonal">{{ playlistName_(pid) }}</v-chip>
              </div>
              <template v-slot:append>
                <v-btn icon="mdi-eye" size="small" variant="text" title="Preview" @click.stop="preview({url: 'file:' + filename, name: filename, media_type: mediaKind(file)})"></v-btn>
                <v-btn icon="mdi-download" size="small" variant="text" title="Download" @click.stop="download(filename)"></v-btn>
              </template>
            </v-list-item>
          </v-list>
          <v-divider></v-divider>
          <v-card-subtitle class="my-1">Used {{ disk_used }} of {{ disk_total }}</v-card-subtitle>
        </v-card>
      </v-col>
    </v-row>

    <div v-if="fileDrag.active" class="file-ghost" :style="{left: fileDrag.x + 'px', top: fileDrag.y + 'px'}" data-test="file-ghost">
      <v-icon size="small">mdi-file-plus</v-icon>
      {{ fileDrag.names.length === 1 ? fileDrag.names[0] : fileDrag.names.length + ' files' }}
    </div>

    <AssetPreview v-model="previewOpen" :asset="previewAsset" />

    <!-- Settings Dialog -->
    <v-dialog v-model="showSettingsDialog" max-width="400px">
      <v-card class="pa-2 pb-0">
        <v-card-title>Playlist settings</v-card-title>
        <v-card-text>
          <v-text-field v-model="playlistName" label="Name" variant="outlined"></v-text-field>
          <v-checkbox v-if="currentPlaylist && !currentPlaylist.is_default" v-model="makeDefault"
                      label="Make this the default playlist" hide-details density="compact" class="mb-2"></v-checkbox>
          <v-text-field
            v-model="defaultDuration"
            label="Default duration"
            type="number"
            suffix="seconds"
            variant="outlined"
            :rules="[v => v > 0 || 'Duration must be positive']"
          ></v-text-field>
        </v-card-text>
        <v-card-actions>
          <v-btn color="red" variant="text" :disabled="!currentPlaylist || currentPlaylist.is_default"
                 @click="deletePlaylist">Delete playlist</v-btn>
          <v-spacer></v-spacer>
          <v-btn text @click="showSettingsDialog = false">Cancel</v-btn>
          <v-btn color="primary" @click="saveSettings">Save</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- New playlist dialog -->
    <v-dialog v-model="showNewPlaylistDialog" max-width="400px">
      <v-card class="pa-2 pb-0">
        <v-card-title>New playlist</v-card-title>
        <v-card-text>
          <v-text-field v-model="newPlaylistName" label="Name" variant="outlined" autofocus
                        @keyup.enter="createPlaylist"></v-text-field>
        </v-card-text>
        <v-card-actions>
          <v-spacer></v-spacer>
          <v-btn text @click="showNewPlaylistDialog = false">Cancel</v-btn>
          <v-btn color="primary" :disabled="!newPlaylistName.trim()" @click="createPlaylist">Create</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- Add URL Dialog -->
    <v-dialog v-model="showAddUrlDialog" max-width="600px">
      <v-card>
        <v-card-title>{{ isEditing ? 'Edit Item' : 'Add URL' }}</v-card-title>
        <v-card-text>
          <v-row dense>
            <v-col cols="12">
              <v-text-field
                v-model="newUrlItem.name"
                label="Name"
                variant="outlined"
                density="compact"
              ></v-text-field>
            </v-col>
            <v-col cols="12">
              <v-text-field
                v-model="newUrlItem.url"
                label="URL"
                variant="outlined"
                density="compact"
                :rules="[v => !!v || 'URL is required']"
              ></v-text-field>
            </v-col>
            <v-col cols="12">
              <div class="d-flex align-center flex-wrap">
                <v-text-field
                  v-model.number="newUrlItem.duration"
                  label="Duration"
                  type="number"
                  suffix="seconds"
                  variant="outlined"
                  density="compact"
                  :rules="[v => v >= 0 || 'Duration must be positive']"
                  :disabled="isIndefinite"
                  hide-details="auto"
                  class="flex-grow-1"
                  style="min-width: 180px"
                ></v-text-field>
                <v-checkbox
                  v-model="isIndefinite"
                  label="Display indefinitely"
                  hide-details
                  class="ml-2"
                  density="compact"
                ></v-checkbox>
              </div>
            </v-col>
            <v-col cols="12" v-if="hasSound(newUrlItem)">
              <div class="d-flex align-center">
                <v-icon class="me-3">{{ newUrlItem.muted ? 'mdi-volume-off' : 'mdi-volume-high' }}</v-icon>
                <v-slider v-model="newUrlItem.volume" min="0" max="100" step="1" hide-details density="compact"
                          :disabled="newUrlItem.muted" label="Volume" thumb-label></v-slider>
                <v-checkbox v-model="newUrlItem.muted" label="Mute" hide-details density="compact" class="ml-4"></v-checkbox>
              </div>
              <div class="text-caption text-medium-emphasis">Volume of this asset only, independent of the system volume.</div>
            </v-col>
            <v-col cols="12" v-if="isWebPage(newUrlItem)">
              <div class="d-flex align-center">
                <v-icon class="me-3">mdi-magnify-plus-outline</v-icon>
                <v-slider v-model="newUrlItem.zoom" min="25" max="500" step="5" hide-details density="compact"
                          label="Zoom" class="flex-grow-1"></v-slider>
                <v-text-field v-model.number="newUrlItem.zoom" type="number" min="25" max="500" step="5" suffix="%"
                              variant="outlined" density="compact" hide-details style="max-width: 7.5rem" class="ml-4"
                              :rules="[v => (v >= 25 && v <= 500) || '25-500']"></v-text-field>
                <v-btn icon="mdi-restore" variant="text" density="comfortable" title="Reset zoom"
                       :disabled="newUrlItem.zoom === 100" @click="newUrlItem.zoom = 100"></v-btn>
              </div>
              <div class="text-caption text-medium-emphasis">Zoom of the page, as a browser's zoom: the page is laid out for a smaller screen.</div>
              <v-switch v-model="newUrlItem.allowPinchZoom" label="Allow pinch zoom (touch panels)" color="primary"
                        hide-details density="compact"></v-switch>
            </v-col>
            <v-col cols="12">
              <div class="text-subtitle-2 mb-2">Object fit (only for images and videos)</div>
              <div class="d-flex justify-space-between">
                <div class="d-flex flex-column align-center">
                  <input type="radio" class="btn-check" name="modal_fit_radio" id="modal_fit_contain" value="contain" autocomplete="off" v-model="newUrlItem.objectFit">
                  <label class="btn pa-0" for="modal_fit_contain">
                    <img class="border rounded" :style="{ backgroundColor: !newUrlItem.autoBackgroundColor ? newUrlItem.backgroundColor : 'black', objectFit: 'contain' }" width="136" height="76" src="data:image/svg+xml,%3Csvg%20style='font-size:%202rem;%20font-family:system-ui,-apple-system,%22Segoe%20UI%22,Roboto,%22Helvetica%20Neue%22,%22Noto%20Sans%22,%22Liberation%20Sans%22,Arial,sans-serif,%22Apple%20Color%20Emoji%22,%22Segoe%20UI%20Emoji%22,%22Segoe%20UI%20Symbol%22,%22Noto%20Color%20Emoji%22;%20-webkit-user-select:%20none;%20-moz-user-select:%20none;%20user-select:%20none;%20text-anchor:%20middle;'%20width='200'%20height='200'%20xmlns='http://www.w3.org/2000/svg'%3E%3Ctitle%3EPlaceholder%3C/title%3E%3Crect%20width='100%25'%20height='100%25'%20fill='%23555555'%3E%3C/rect%3E%3Ccircle%20cx='100'%20cy='100'%20r='100'%20fill='%23dee2e6'%3E%3C/circle%3E%3Ctext%20x='50%25'%20y='50%25'%20fill='%23868e96'%20dy='.3em'%3EContain%3C/text%3E%3C/svg%3E">
                  </label>
                </div>
                <div class="d-flex flex-column align-center">
                  <input type="radio" class="btn-check" name="modal_fit_radio" id="modal_fit_cover" value="cover" autocomplete="off" v-model="newUrlItem.objectFit">
                  <label class="btn pa-0" for="modal_fit_cover">
                    <img class="border rounded" style="object-fit: cover;" width="136" height="76" src="data:image/svg+xml,%3Csvg%20style='font-size:%202rem;%20font-family:system-ui,-apple-system,%22Segoe%20UI%22,Roboto,%22Helvetica%20Neue%22,%22Noto%20Sans%22,%22Liberation%20Sans%22,Arial,sans-serif,%22Apple%20Color%20Emoji%22,%22Segoe%20UI%20Emoji%22,%22Segoe%20UI%20Symbol%22,%22Noto%20Color%20Emoji%22;%20-webkit-user-select:%20none;%20-moz-user-select:%20none;%20user-select:%20none;%20text-anchor:%20middle;'%20width='200'%20height='200'%20xmlns='http://www.w3.org/2000/svg'%3E%3Ctitle%3EPlaceholder%3C/title%3E%3Crect%20width='100%25'%20height='100%25'%20fill='%23555555'%3E%3C/rect%3E%3Ccircle%20cx='100'%20cy='100'%20r='100'%20fill='%23dee2e6'%3E%3C/circle%3E%3Ctext%20x='50%25'%20y='50%25'%20fill='%23868e96'%20dy='.3em'%3ECover%3C/text%3E%3C/svg%3E">
                  </label>
                </div>
                <div class="d-flex flex-column align-center">
                  <input type="radio" class="btn-check" name="modal_fit_radio" id="modal_fit_fill" value="fill" autocomplete="off" v-model="newUrlItem.objectFit">
                  <label class="btn pa-0" for="modal_fit_fill">
                    <img class="border rounded" style="object-fit: fill;" width="136" height="76" src="data:image/svg+xml,%3Csvg%20style='font-size:%202rem;%20font-family:system-ui,-apple-system,%22Segoe%20UI%22,Roboto,%22Helvetica%20Neue%22,%22Noto%20Sans%22,%22Liberation%20Sans%22,Arial,sans-serif,%22Apple%20Color%20Emoji%22,%22Segoe%20UI%20Emoji%22,%22Segoe%20UI%20Symbol%22,%22Noto%20Color%20Emoji%22;%20-webkit-user-select:%20none;%20-moz-user-select:%20none;%20user-select:%20none;%20text-anchor:%20middle;'%20width='200'%20height='200'%20xmlns='http://www.w3.org/2000/svg'%3E%3Ctitle%3EPlaceholder%3C/title%3E%3Crect%20width='100%25'%20height='100%25'%20fill='%23555555'%3E%3C/rect%3E%3Ccircle%20cx='100'%20cy='100'%20r='100'%20fill='%23dee2e6'%3E%3C/circle%3E%3Ctext%20x='50%25'%20y='50%25'%20fill='%23868e96'%20dy='.3em'%3EFill%3C/text%3E%3C/svg%3E">
                  </label>
                </div>
              </div>
            </v-col>
            <v-col cols="12">
              <div class="d-flex align-center">
                <v-menu :close-on-content-click="false" location="bottom start">
                  <template v-slot:activator="{ props }">
                    <v-text-field
                      v-model="newUrlItem.backgroundColor"
                      label="Background color (only for images and videos)"
                      variant="outlined"
                      density="compact"
                      :disabled="newUrlItem.autoBackgroundColor"
                      class="flex-grow-1"
                      v-bind="props"
                      readonly
                    >
                      <template v-slot:prepend-inner>
                        <div
                          :style="{
                            backgroundColor: newUrlItem.backgroundColor,
                            width: '24px',
                            height: '24px',
                            border: '1px solid #ccc',
                            borderRadius: '4px'
                          }"
                        ></div>
                      </template>
                    </v-text-field>
                  </template>
                  <v-color-picker
                    v-model="newUrlItem.backgroundColor"
                    mode="hex"
                    :modes="['hex', 'rgb', 'hsl']"
                  ></v-color-picker>
                </v-menu>
                <v-checkbox
                  v-model="newUrlItem.autoBackgroundColor"
                  label="Auto (images only)"
                  hide-details
                  class="ml-4 mb-6"
                ></v-checkbox>
              </div>
            </v-col>
            <v-col cols="12" md="6">
              <v-text-field
                v-model="newUrlItem.enableDate"
                label="Enable date"
                type="datetime-local"
                variant="outlined"
                density="compact"
              ></v-text-field>
            </v-col>
            <v-col cols="12" md="6">
              <v-text-field
                v-model="newUrlItem.disableDate"
                label="Disable date"
                type="datetime-local"
                variant="outlined"
                density="compact"
              ></v-text-field>
            </v-col>
          </v-row>
        </v-card-text>
        <v-card-actions>
          <v-spacer></v-spacer>
          <v-btn text @click="showAddUrlDialog = false">Cancel</v-btn>
          <v-btn color="primary" @click="saveUrlItem">Save</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- Delete playlist dialog -->
    <v-dialog v-model="showDeletePlaylistDialog" max-width="400px">
      <v-card>
        <v-card-title class="mt-2 ml-2">
          <span class="text-h5">Delete the playlist "{{ playlistToDelete.name }}" and its assets?</span>
        </v-card-title>
        <v-card-actions>
          <v-spacer></v-spacer>
          <v-btn variant="text" autofocus @click="showDeletePlaylistDialog = false">
            Cancel
          </v-btn>
          <v-btn color="error" variant="text" @click="confirmDeletePlaylist">
            Delete
          </v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- Delete files dialog: only when a file is used by a playlist -->
    <v-dialog v-model="showDeleteFilesDialog" max-width="400px">
      <v-card>
        <v-card-title class="mt-2 ml-2">
          <span class="text-h5">Delete the selected files?</span>
        </v-card-title>
        <v-card-text>
          Used in: {{ filesUsedIn }}
        </v-card-text>
        <v-card-actions>
          <v-spacer></v-spacer>
          <v-btn variant="text" autofocus @click="showDeleteFilesDialog = false">
            Cancel
          </v-btn>
          <v-btn color="error" variant="text" @click="confirmDeleteFiles">
            Delete
          </v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- Upload check: videos the board may not play well -->
    <v-dialog v-model="showVideoCheckDialog" max-width="500px" persistent>
      <v-card>
        <v-card-title class="mt-2 ml-2">
          <span class="text-h5">{{ videoChecks.length === 1 ? 'This video may not play well' : 'Some videos may not play well' }}</span>
        </v-card-title>
        <v-card-text>
          <div v-for="c in videoChecks" :key="c.file.name" class="mb-2">
            <v-icon :color="c.verdict.level === 'fail' ? 'error' : 'warning'" size="small" class="mr-1">
              {{ c.verdict.level === 'fail' ? 'mdi-alert-circle' : 'mdi-alert' }}
            </v-icon>
            <strong>{{ c.file.name }}</strong>: {{ c.verdict.reasons.join(', ') }}
          </div>
          <div v-if="videoSuggestion" class="mt-3 text-medium-emphasis">Better: {{ videoSuggestion }}</div>
        </v-card-text>
        <v-card-actions>
          <v-spacer></v-spacer>
          <v-btn variant="text" autofocus @click="cancelVideoCheck">Cancel</v-btn>
          <v-btn variant="text" @click="confirmVideoCheck">Upload anyway</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <v-snackbar v-model="snackbar" :color="snackbarColor" :timeout="8000" multi-line>{{ snackbarText }}</v-snackbar>
  </v-container>
</template>

<script setup>
import {api, onOpen} from '@/api'
import draggable from 'vuedraggable';
import AssetPreview from '@/components/AssetPreview.vue';
import {ref, reactive, computed, watch, onMounted, onBeforeUnmount} from 'vue';
import wasmUrl from 'mediainfo.js/MediaInfoModule.wasm?url';
import {assess, looksLikeVideo} from '@/utils/mediaAssess';
import {probeVideo} from '@/utils/mediaProbe';
import {isWebAsset, reloadNotice} from '@/utils/reloadPage';
import {dragNames, droppedFiles, hasFiles, insertIndex} from '@/utils/fileDrop';

const mediaFiles = ref({});
const disk_used = ref('');
const disk_total = ref('');

const selectedFiles = ref([]);
const fileInput = ref(null);

const playlists = api.Scheduler.playlists.use({pick: 'playlists', initial: []});
const selectedPlaylist = ref(null);
const currentPlaylist = computed(() => playlists.value.find(p => p.playlist_id === selectedPlaylist.value));
const otherPlaylists = computed(() => playlists.value.filter(p => p.playlist_id !== selectedPlaylist.value));
const usedIn = ref({});
const playlistName = ref('');
const makeDefault = ref(false);
const playlistName_ = (pid) => playlists.value.find(p => p.playlist_id === pid)?.name ?? pid;
const showNewPlaylistDialog = ref(false);
const newPlaylistName = ref('');
const playlistItems = ref([]);

const hoveredRow = ref(null);
// A touch screen has no hover: the row handle is always shown and Sortable drags with its own pointer code (native drag needs a long press)
const coarse = window.matchMedia?.('(pointer: coarse)').matches ?? false;
const isReloading = ref(false);
const showSettingsDialog = ref(false);
const showDeletePlaylistDialog = ref(false);
const playlistToDelete = ref({id: null, name: ''});
const showDeleteFilesDialog = ref(false);
const filesUsedIn = ref('');
const snackbar = ref(false);
const snackbarText = ref('');
const snackbarColor = ref('success');
const defaultDuration = ref(30);
const current_asset = ref(null);

// Add URL Dialog State
const showAddUrlDialog = ref(false);
const isEditing = ref(false);
const newUrlItem = ref({
  uuid: null,
  name: '',
  url: '',
  duration: 30,
  objectFit: 'contain',
  backgroundColor: '#000000',
  autoBackgroundColor: true,
  enableDate: null,
  disableDate: null,
  volume: 100,
  muted: false,
  media_type: undefined
});

const previousDuration = ref(30);

const isIndefinite = computed({
  get: () => newUrlItem.value.duration === 0,
  set: (val) => {
    if (val) {
      if (newUrlItem.value.duration > 0) previousDuration.value = newUrlItem.value.duration;
      newUrlItem.value.duration = 0;
    } else {
      newUrlItem.value.duration = previousDuration.value > 0 ? previousDuration.value : 30;
    }
  }
});


// Messages about a playlist carry its id: only the one on screen is shown
const isSelected = data => data.playlist_id === selectedPlaylist.value

api.Scheduler.assets.on(data => {
  if (isSelected(data)) playlistItems.value = data.items;
})

api.Scheduler.current.on(data => {
  if (isSelected(data)) current_asset.value = data.current;
})

api.Scheduler.files.on(data => {
  mediaFiles.value = data.files;
  disk_used.value = data.disk_used;
  disk_total.value = data.disk_total;
  usedIn.value = data.used_in ?? {};
}, {init: true})

api.Scheduler.default_duration.on(data => {
  if (isSelected(data)) defaultDuration.value = data.duration;
})

// Show the first (default) playlist at the start, and a valid one when the one on screen disappears
watch(playlists, list => {
  if (!list.some(p => p.playlist_id === selectedPlaylist.value)) {
    selectedPlaylist.value = (list.find(p => p.is_default) ?? list[0])?.playlist_id ?? null;
  }
}, {deep: true});

// What a playlist shows is asked for when it is selected, and again whenever the connection comes back
function refreshPlaylist() {
  if (!selectedPlaylist.value) return;
  const args = {playlist_id: selectedPlaylist.value};
  api.Scheduler.assets(args);
  api.Scheduler.current(args);
  api.Scheduler.default_duration(args);
}

watch(selectedPlaylist, () => {
  playlistItems.value = [];
  current_asset.value = null;
  refreshPlaylist();
});
onOpen(refreshPlaylist);

const openSettings = () => {
  playlistName.value = currentPlaylist.value?.name ?? '';
  makeDefault.value = false;
  showSettingsDialog.value = true;
};

const hasSound = (item) => item.media_type === 2 || item.media_type === 3 || item.media_type === undefined || item.media_type === -1;

// A web page, or something whose type is not known yet (the viewer then probes it and may well show a page)
const isWebPage = (item) => item.media_type === 0 || item.media_type === undefined || item.media_type === -1;

const openNewPlaylistDialog = () => {
  newPlaylistName.value = '';
  showNewPlaylistDialog.value = true;
};

const createPlaylist = () => {
  if (!newPlaylistName.value.trim()) return;
  api.Scheduler.create_playlist({name: newPlaylistName.value.trim()});
  showNewPlaylistDialog.value = false;
};

const deletePlaylist = () => {
  if (!currentPlaylist.value || currentPlaylist.value.is_default) return;
  // the name is kept here: the dialog must show the playlist it was opened for
  playlistToDelete.value = {id: selectedPlaylist.value, name: currentPlaylist.value.name};
  showDeletePlaylistDialog.value = true;
};

const confirmDeletePlaylist = () => {
  api.Scheduler.delete_playlist({playlist_id: playlistToDelete.value.id});
  showDeletePlaylistDialog.value = false;
  showSettingsDialog.value = false;
};

const notify = (text, color = 'success') => {
  snackbarText.value = text;
  snackbarColor.value = color;
  snackbar.value = true;
};


// Reloads the web page the viewer shows for the selected playlist; the icon turns until the server answers
const canReload = computed(() => !!selectedPlaylist.value && isWebAsset(current_asset.value));
let reloadTimer = null;
const reload = () => {
  if (isReloading.value || !canReload.value) return;
  isReloading.value = true;
  clearTimeout(reloadTimer);
  reloadTimer = setTimeout(() => { isReloading.value = false; }, 5000); // no answer: the button works again
  api.Scheduler.reload_pages({playlist_id: selectedPlaylist.value});
};
api.Scheduler.reload_pages.on(data => {
  clearTimeout(reloadTimer);
  isReloading.value = false;
  const text = reloadNotice(data);
  if (text) notify(text, data?.error ? 'error' : 'info');
});

const back = () => {api.Scheduler.previous_asset({playlist_id: selectedPlaylist.value})};
const next = () => {api.Scheduler.next_asset({playlist_id: selectedPlaylist.value})};

const triggerFileUpload = () => fileInput.value.click();

// What this board plays without dropping frames (null until the node answers: then nothing is checked)
const mediaRules = ref(null);
api.Scheduler.media_limits.on(data => {
  mediaRules.value = data;
}, {init: true});

const showVideoCheckDialog = ref(false);
const videoChecks = ref([]);
let pendingFiles = [];
const videoSuggestion = computed(() => videoChecks.value.map(c => c.verdict.suggestion).find(Boolean) ?? '');

// The videos of the selection whose header says the board may not play them well
const checkVideos = async files => {
  if (!mediaRules.value) return [];
  const found = [];
  for (const file of files) {
    if (!looksLikeVideo(file)) continue;
    const verdict = assess(await probeVideo(file, {wasmUrl}).catch(() => null), mediaRules.value);
    if (verdict.level !== 'ok') found.push({file, verdict});
  }
  return found;
};

const uploadFiles = async files => {
  const failed = [];
  for (const file of files) {
    const formData = new FormData();
    formData.append('files', file);

    try {
      const response = await fetch(`/api/scheduler/upload`, {
        method: 'POST',
        body: formData,
        credentials: "include"
      });

      if (!response.ok || response.status !== 201) {
        // the server explains a refusal in `detail` (FastAPI), otherwise the status text is shown
        const body = await response.json().catch(() => ({}));
        const reason = typeof body.detail === 'string' ? body.detail : response.statusText;
        console.error(`Failed to upload ${file.name}: ${reason}`);
        failed.push(`${file.name} (${reason})`);
      }
    } catch (error) {
      console.error(`Error uploading ${file.name}:`, error);
      failed.push(file.name);
    }
  }

  if (failed.length) notify(`Upload failed: ${failed.join(', ')}`, 'error');
};

const handleFileUpload = async (event) => {
  const files = Array.from(event.target.files ?? []);
  // Clear the input so the same file can be selected again if needed
  event.target.value = '';
  addFiles(files);
};

// The Upload button and a drop of files take this one path: header check of the videos, then the upload
const addFiles = async (files) => {
  if (!files.length) return;

  const checks = await checkVideos(files);
  if (!checks.length) return uploadFiles(files);
  pendingFiles = files;
  videoChecks.value = checks;
  showVideoCheckDialog.value = true;
};

const cancelVideoCheck = () => {
  showVideoCheckDialog.value = false;
  pendingFiles = [];
};

const confirmVideoCheck = () => {
  showVideoCheckDialog.value = false;
  const files = pendingFiles;
  pendingFiles = [];
  uploadFiles(files);
};

// a click on the row opens the preview; selection is the checkbox only
const previewFile = (filename, file) => {
  if (Date.now() < noClickUntil) return;   // the click that ends a drag is not a preview
  preview({url: 'file:' + filename, name: filename, media_type: mediaKind(file)});
};

const toggleSelection = (filename) => {
  if (Date.now() < noClickUntil) return;   // the click that ends a drag is not a selection
  const index = selectedFiles.value.indexOf(filename);
  if (index > -1) {
    selectedFiles.value.splice(index, 1);
  } else {
    selectedFiles.value.push(filename);
  }
};

const selectAll = () => {
  selectedFiles.value = Object.keys(mediaFiles.value);
};

const deselectAll = () => {
  selectedFiles.value = [];
};

const addSelected = () => {
  api.Scheduler.add_file_assets({items: [... selectedFiles.value], playlist_id: selectedPlaylist.value});
  deselectAll();
}

const deleteSelected = () => {
  const using = [...new Set(selectedFiles.value.flatMap(f => usedIn.value[f] ?? []))].map(playlistName_);
  if (using.length) {
    filesUsedIn.value = using.join(', ');
    showDeleteFilesDialog.value = true;
    return;
  }
  confirmDeleteFiles();
}

const confirmDeleteFiles = () => {
  api.Scheduler.delete_files({files: [... selectedFiles.value]});
  showDeleteFilesDialog.value = false;
  deselectAll();
}

const previewOpen = ref(false);
const previewAsset = ref(null);
const preview = (asset) => {
  previewAsset.value = asset;
  previewOpen.value = true;
};
// the uploads list carries the MIME type, a playlist item the numeric media type
const mediaKind = (file) => {
  const mime = file.mime ?? '';
  if (mime.includes('image')) return 1;
  if (mime.includes('video')) return 2;
  if (mime.includes('audio')) return 3;
  return 0;
};

const download = (filename) => {
  const link = document.createElement('a');
  link.href = '/uploaded/' + encodeURIComponent(filename);
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
};

const downloadSelected = () => {
  selectedFiles.value.forEach(download);
  deselectAll();
}

const durationToText = (duration) => {
  if (duration === 0)
    return 'forever';
  else {
    let [h, m, s] = new Date(duration * 1000).toISOString().slice(11, 19).split(':');
    if (h > 0) h += ' h'; else h = '';
    if (m > 0) m += ' min'; else m = '';
    return `${h} ${m} ${s} sec`;
  }
}

const saveSettings = () => {
  const name = playlistName.value.trim();
  if (name && currentPlaylist.value && name !== currentPlaylist.value.name) {
    api.Scheduler.rename_playlist({playlist_id: selectedPlaylist.value, name});
  }
  if (makeDefault.value) api.Scheduler.set_default_playlist({playlist_id: selectedPlaylist.value});
  api.Scheduler.set_default_duration({duration: defaultDuration.value, playlist_id: selectedPlaylist.value});
  showSettingsDialog.value = false;
};

const openAddUrlDialog = () => {
  isEditing.value = false;
  newUrlItem.value = {
    uuid: null,
    name: '',
    url: '',
    duration: defaultDuration.value,
    objectFit: 'contain',
    backgroundColor: null,
    autoBackgroundColor: true,
    enableDate: null,
    disableDate: null,
    volume: 100,
    muted: false,
    zoom: 100,
    allowPinchZoom: false,
    media_type: undefined
  };
  previousDuration.value = defaultDuration.value;
  showAddUrlDialog.value = true;
};

const openEditDialog = (item) => {
  isEditing.value = true;

  // Map fit value to string
  let fitValue = 'contain';
  if (item.fit === 1) fitValue = 'cover';
  else if (item.fit === 2) fitValue = 'fill';

  newUrlItem.value = {
    uuid: item.uuid,
    name: item.name || '',
    url: item.url || '',
    duration: item.duration,
    objectFit: fitValue,
    backgroundColor: item.bg_color || '#000000',
    autoBackgroundColor: item.bg_color === null,
    enableDate: item.ena_date,
    disableDate: item.dis_date,
    volume: Math.round((item.volume ?? 1) * 100),
    muted: item.muted ?? false,
    zoom: Math.round((item.zoom ?? 1) * 100),
    allowPinchZoom: item.allow_pinch_zoom ?? false,
    media_type: item.media_type
  };

  if (item.duration > 0) {
    previousDuration.value = item.duration;
  } else {
    previousDuration.value = defaultDuration.value;
  }

  showAddUrlDialog.value = true;
};

const saveUrlItem = () => {
  if (!newUrlItem.value.url) return; // Basic validation

  // Map fit string back to integer
  let fitInt = 0;
  if (newUrlItem.value.objectFit === 'cover') fitInt = 1;
  else if (newUrlItem.value.objectFit === 'fill') fitInt = 2;

  // Prepare payload
  const payload = {
    uuid: newUrlItem.value.uuid,
    name: newUrlItem.value.name,
    url: newUrlItem.value.url,
    duration: newUrlItem.value.duration,
    fit: fitInt,
    bg_color: newUrlItem.value.autoBackgroundColor ? null : newUrlItem.value.backgroundColor,
    ena_date: newUrlItem.value.enableDate,
    dis_date: newUrlItem.value.disableDate,
    volume: newUrlItem.value.volume / 100,
    muted: newUrlItem.value.muted,
    // A cleared or out-of-range field never reaches the server as such (it would refuse the whole edit)
    zoom: Math.min(5, Math.max(0.25, (Number(newUrlItem.value.zoom) || 100) / 100)),
    allow_pinch_zoom: newUrlItem.value.allowPinchZoom
  };

  if (isEditing.value) {
    api.Scheduler.edit_asset({...payload, playlist_id: selectedPlaylist.value});
  } else {
    api.Scheduler.add_url_assets({items: [payload], playlist_id: selectedPlaylist.value});
  }

  showAddUrlDialog.value = false;
};

// ── files from the desktop: dropped anywhere on the page, uploaded like the Upload button does ──────────────
const osDrop = ref(false);
let osDepth = 0;
const onOsDragEnter = (e) => {
  if (!hasFiles(e.dataTransfer)) return;
  e.preventDefault();
  osDepth += 1;
  osDrop.value = true;
};
const onOsDragOver = (e) => {
  if (!hasFiles(e.dataTransfer)) return;
  e.preventDefault();                      // without this the browser opens the file in the tab
  e.dataTransfer.dropEffect = 'copy';
};
const onOsDragLeave = (e) => {
  if (!hasFiles(e.dataTransfer)) return;
  osDepth = Math.max(0, osDepth - 1);
  if (!osDepth) osDrop.value = false;
};
const onOsDrop = (e) => {
  if (!hasFiles(e.dataTransfer)) return;
  e.preventDefault();
  osDepth = 0;
  osDrop.value = false;
  addFiles(droppedFiles(e.dataTransfer));
};

// ── a file of the Files list dragged into the playlist: added at the drop position ─────────────────────────
// Pointer events, not HTML5 drag: the same code serves mouse, pen and touch (the handle has touch-action none).
const fileDrag = reactive({active: false, over: false, index: 0, names: [], x: 0, y: 0, pointerY: 0});
const playlistCard = ref(null);
let noClickUntil = 0;
let pending = null;      // pointer pressed on a file row, not yet moved far enough to be a drag
let scrollTimer = null;
const DRAG_START_PX = 6;

const rowMiddles = () => {
  const rows = document.querySelectorAll('.playlist-list .v-list-item');
  return Array.from(rows, r => { const b = r.getBoundingClientRect(); return b.top + b.height / 2; });
};

const onFilePointerDown = (e, filename) => {
  if (pending || fileDrag.active) return;
  if (e.pointerType === 'mouse' && e.button !== 0) return;
  if (e.target.closest('.v-btn')) return;
  // a finger on the row scrolls the list: only the handle starts a drag by touch
  if (e.pointerType === 'touch' && !e.target.closest('.file-handle')) return;
  pending = {id: e.pointerId, x: e.clientX, y: e.clientY, filename};
  window.addEventListener('pointermove', onFilePointerMove);
  window.addEventListener('pointerup', onFilePointerUp);
  window.addEventListener('pointercancel', endFileDrag);
  window.addEventListener('keydown', onFileDragKey);
};

const onFilePointerMove = (e) => {
  if (!pending || e.pointerId !== pending.id) return;
  if (!fileDrag.active) {
    if (Math.hypot(e.clientX - pending.x, e.clientY - pending.y) < DRAG_START_PX) return;
    fileDrag.names = dragNames(pending.filename, selectedFiles.value, Object.keys(mediaFiles.value));
    fileDrag.active = true;
    scrollTimer = setInterval(autoScroll, 30);
    window.getSelection()?.removeAllRanges();
  }
  e.preventDefault();
  fileDrag.x = e.clientX + 12;
  fileDrag.y = e.clientY + 12;
  fileDrag.pointerY = e.clientY;
  const box = playlistCard.value?.$el.getBoundingClientRect();
  fileDrag.over = Boolean(box) && e.clientX >= box.left && e.clientX <= box.right && e.clientY >= box.top && e.clientY <= box.bottom;
  if (fileDrag.over) fileDrag.index = insertIndex(rowMiddles(), e.clientY);
};

// near the top or bottom edge of the window the page scrolls, so a long playlist can be reached
const autoScroll = () => {
  const y = fileDrag.pointerY ?? 0;
  const edge = 60;
  if (y < edge) window.scrollBy(0, -Math.ceil((edge - y) / 4));
  else if (y > window.innerHeight - edge) window.scrollBy(0, Math.ceil((y - (window.innerHeight - edge)) / 4));
};

const onFilePointerUp = (e) => {
  if (!pending || e.pointerId !== pending.id) return;
  if (fileDrag.active) {
    if (fileDrag.over && selectedPlaylist.value) {
      const names = [...fileDrag.names];
      api.Scheduler.add_file_assets({items: names, playlist_id: selectedPlaylist.value, position: fileDrag.index});
      selectedFiles.value = selectedFiles.value.filter(n => !names.includes(n));
    }
    noClickUntil = Date.now() + 300;
  }
  endFileDrag();
};

const onFileDragKey = (e) => { if (e.key === 'Escape') { noClickUntil = Date.now() + 300; endFileDrag(); } };

function endFileDrag() {
  pending = null;
  fileDrag.active = false;
  fileDrag.over = false;
  clearInterval(scrollTimer);
  scrollTimer = null;
  window.removeEventListener('pointermove', onFilePointerMove);
  window.removeEventListener('pointerup', onFilePointerUp);
  window.removeEventListener('pointercancel', endFileDrag);
  window.removeEventListener('keydown', onFileDragKey);
}

onMounted(() => {
  document.addEventListener('dragenter', onOsDragEnter);
  document.addEventListener('dragover', onOsDragOver);
  document.addEventListener('dragleave', onOsDragLeave);
  document.addEventListener('drop', onOsDrop);
});
onBeforeUnmount(() => {
  document.removeEventListener('dragenter', onOsDragEnter);
  document.removeEventListener('dragover', onOsDragOver);
  document.removeEventListener('dragleave', onOsDragLeave);
  document.removeEventListener('drop', onOsDrop);
  endFileDrag();
});

const onDraggableUpdate = (event) => {
  api.Scheduler.reorder_assets({from_i: event.oldIndex, to_i: event.newIndex, playlist_id: selectedPlaylist.value});
}
</script>

<style scoped>
.files-list :deep(.v-list-item) {
  padding-inline-start: 0 !important;
}

.playlist-list :deep(.v-list-item__prepend),
.playlist-list :deep(.v-list-item__append) {
  align-self: center;
}

.files-card, .playlist-card { position: relative; }

.files-card.drop-files {
  outline: 2px dashed rgb(41, 98, 255);
  outline-offset: -2px;
}

.drop-files-note {
  position: absolute;
  inset: 0;
  z-index: 3;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  background: rgba(var(--v-theme-surface), 0.88);
  color: rgb(41, 98, 255);
  font-weight: 500;
  pointer-events: none;
}

.playlist-card.file-drag-over {
  outline: 2px dashed rgb(41, 98, 255);
  outline-offset: -2px;
}

.playlist-list :deep(.v-list-item.drop-before) { box-shadow: inset 0 3px 0 rgb(41, 98, 255); }
.playlist-list :deep(.v-list-item.drop-after) { box-shadow: inset 0 -3px 0 rgb(41, 98, 255); }

.drop-empty {
  padding: 16px;
  text-align: center;
  color: rgb(41, 98, 255);
  font-weight: 500;
}

.file-row { cursor: grab; user-select: none; -webkit-user-select: none; }
.file-row.file-dragged { opacity: 0.5; }
/* the playlist row handle: a finger on it drags, it does not scroll */
.playlist-list .mdi-drag-horizontal { touch-action: none; padding: 10px; margin: -10px; box-sizing: content-box; }
.file-handle { position: relative; z-index: 1; touch-action: none; cursor: grab; margin-inline: 4px 0; padding: 12px 6px; box-sizing: content-box; opacity: 0.7; }

.file-ghost {
  position: fixed;
  z-index: 3000;
  pointer-events: none;
  max-width: 260px;
  padding: 4px 10px;
  border-radius: 16px;
  background: rgb(41, 98, 255);
  color: white;
  font-size: 0.875rem;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.35);
}

.selected-title-bar {
  background-color: rgba(41, 98, 255, 0.15);
}

/* inset bars, not borders: a border would push the content of the playing row 4 px inward on both sides */
.active-item {
  box-shadow: inset 4px 0 0 rgb(41, 98, 255), inset -4px 0 0 rgb(41, 98, 255);
}

.truncate-text {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 1px;
}

.rotating {
  animation: rotating 0.5s linear infinite;
}

@keyframes rotating {
  from {
    transform: rotate(0deg);
  }
  to {
    transform: rotate(360deg);
  }
}

/* Stili per i radio button personalizzati */
.btn-check {
  position: absolute;
  clip: rect(0, 0, 0, 0);
  pointer-events: none;
}

.btn-check:checked + .btn img {
  border-color: #0d6efd !important;
  border-width: 3px !important;
}

/* Phone: the playlist tabs keep a row of their own above the actions, so the name stays visible and selectable */
@media (max-width: 599.98px) {
  .playlist-head { flex-wrap: wrap; row-gap: 4px; }
  .playlist-tabs { flex: 1 1 140px; min-width: 0; }
  .playlist-spacer { display: none; }
  .playlist-head > .d-flex { margin-left: auto; flex-wrap: wrap; justify-content: flex-end; }
  .playlist-head > .d-flex > .mr-4, .playlist-head > .d-flex > .ml-4 { margin-inline: 0 !important; }
}
</style>
