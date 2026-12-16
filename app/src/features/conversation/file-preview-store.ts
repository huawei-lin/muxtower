import { create } from 'zustand'

export type FilePreviewMode = 'pane' | 'window'

export interface FilePreviewSessionState {
  /** Open file path for this session (`null` when closed). */
  path: string | null
  /** Incremented on each fresh open (after close or switching file) so reopening fetches fresh disk content
   *  while switching away from a session/tab and returning keeps the cached preview without reloading. */
  openId: number
  /** Right-docked side pane vs popped-out window dialog. */
  mode: FilePreviewMode
  /** Window fullscreen toggle (used when `mode === 'window'`). */
  fullscreen: boolean
  /** Source vs rendered preview toggle (Markdown, HTML, SVG, CSV). */
  showSource: boolean
  /** Custom resized sidebar width in pixels (`null` = default width). */
  paneWidth: number | null
  /** Saved vertical scroll position of the docked preview pane body. */
  scrollTop: number
}

export const DEFAULT_FILE_PREVIEW_STATE: FilePreviewSessionState = {
  path: null,
  openId: 0,
  mode: 'pane',
  fullscreen: false,
  showSource: false,
  paneWidth: null,
  scrollTop: 0,
}

export const filePreviewKey = (daemonId: string, sessionId: string) => `${daemonId}/${sessionId}`

interface FilePreviewStore {
  byKey: Record<string, FilePreviewSessionState>
  nextOpenId: number
  open: (key: string, path: string) => void
  close: (key: string) => void
  setMode: (key: string, mode: FilePreviewMode) => void
  setFullscreen: (key: string, fullscreen: boolean) => void
  setShowSource: (key: string, showSource: boolean) => void
  setPaneWidth: (key: string, paneWidth: number | null) => void
  setScrollTop: (key: string, scrollTop: number) => void
  clear: (key: string) => void
  clearAll: () => void
}

/** Per-session in-memory file preview state (open file, docked/window mode, width, Source toggle, and scroll
 *  position) so switching between sessions or open tabs preserves each session's preview intact. */
export const useFilePreviewStore = create<FilePreviewStore>((set) => ({
  byKey: {},
  nextOpenId: 1,
  open: (key, path) =>
    set((s) => {
      const prev = s.byKey[key]
      if (prev?.path === path) return s
      const openId = s.nextOpenId
      return {
        nextOpenId: openId + 1,
        byKey: {
          ...s.byKey,
          [key]: {
            ...DEFAULT_FILE_PREVIEW_STATE,
            paneWidth: prev?.paneWidth ?? null,
            path,
            openId,
          },
        },
      }
    }),
  close: (key) =>
    set((s) => {
      const prev = s.byKey[key]
      if (!prev || prev.path === null) return s
      return {
        byKey: {
          ...s.byKey,
          [key]: {
            ...DEFAULT_FILE_PREVIEW_STATE,
            paneWidth: prev.paneWidth,
          },
        },
      }
    }),
  setMode: (key, mode) =>
    set((s) => {
      const prev = s.byKey[key] ?? DEFAULT_FILE_PREVIEW_STATE
      if (prev.mode === mode) return s
      return { byKey: { ...s.byKey, [key]: { ...prev, mode } } }
    }),
  setFullscreen: (key, fullscreen) =>
    set((s) => {
      const prev = s.byKey[key] ?? DEFAULT_FILE_PREVIEW_STATE
      if (prev.fullscreen === fullscreen) return s
      return { byKey: { ...s.byKey, [key]: { ...prev, fullscreen } } }
    }),
  setShowSource: (key, showSource) =>
    set((s) => {
      const prev = s.byKey[key] ?? DEFAULT_FILE_PREVIEW_STATE
      if (prev.showSource === showSource) return s
      return { byKey: { ...s.byKey, [key]: { ...prev, showSource } } }
    }),
  setPaneWidth: (key, paneWidth) =>
    set((s) => {
      const prev = s.byKey[key] ?? DEFAULT_FILE_PREVIEW_STATE
      if (prev.paneWidth === paneWidth) return s
      return { byKey: { ...s.byKey, [key]: { ...prev, paneWidth } } }
    }),
  setScrollTop: (key, scrollTop) =>
    set((s) => {
      const prev = s.byKey[key] ?? DEFAULT_FILE_PREVIEW_STATE
      if (prev.scrollTop === scrollTop) return s
      return { byKey: { ...s.byKey, [key]: { ...prev, scrollTop } } }
    }),
  clear: (key) =>
    set((s) => {
      if (!(key in s.byKey)) return s
      const { [key]: _, ...rest } = s.byKey
      return { byKey: rest }
    }),
  clearAll: () => set({ byKey: {} }),
}))
