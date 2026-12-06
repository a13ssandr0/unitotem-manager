// Drag and drop helpers of the Scheduler page. Pure: the page passes DataTransfer-like objects and measured positions.

// A drag that carries files from the desktop (an in-page drag has no 'Files' type)
export function hasFiles(dataTransfer) {
  return Boolean(dataTransfer) && Array.from(dataTransfer.types ?? []).includes('Files')
}

// The files of a drop, folders left out. Must be called inside the drop event: the browser empties the DataTransfer after it.
export function droppedFiles(dataTransfer) {
  if (!dataTransfer) return []
  const items = Array.from(dataTransfer.items ?? [])
  if (items.length) {
    const files = []
    for (const item of items) {
      if (item.kind !== 'file') continue
      const entry = typeof item.webkitGetAsEntry === 'function' ? item.webkitGetAsEntry() : null
      if (entry?.isDirectory) continue
      const file = item.getAsFile()
      if (file) files.push(file)
    }
    return files
  }
  // no item list: a dropped folder shows up as a file of no type whose size is a block multiple (or 0); a real file is kept
  return Array.from(dataTransfer.files ?? []).filter(f => f.type || (f.size > 0 && f.size % 4096 !== 0))
}

// Which files a drag of `name` carries: the whole selection when `name` is part of it (in list order), else just that file
export function dragNames(name, selected, order) {
  if (!selected.includes(name)) return [name]
  return order.filter(n => selected.includes(n))
}

// Index at which a drop at height `y` inserts, given the vertical middle of every row (top to bottom)
export function insertIndex(middles, y) {
  let index = 0
  for (const m of middles) if (y > m) index += 1
  return index
}
