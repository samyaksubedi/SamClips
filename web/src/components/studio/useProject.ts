// components/studio/useProject.ts — the editor's project state:
//   update()   change the project (slider drags within 600 ms merge into ONE undo step)
//   undo/redo  step through the history (max 100 steps)
//   autosave   saved to the backend 1.2 s after the last change (and on Ctrl+S / leaving)
import { useCallback, useEffect, useRef, useState } from 'react'
import { studio, type Project } from '@/lib/studio'

const MAX_HISTORY = 100
const MERGE_MS = 600
const SAVE_DELAY = 1200

export type SaveState = 'saved' | 'saving' | 'unsaved' | 'error'

export function useProject(initial: Project) {
  const [project, setProject] = useState(initial)
  const past = useRef<Project[]>([])
  const future = useRef<Project[]>([])
  // The last change's "merge key" + time: repeated changes of the same thing merge into one undo step
  const lastEdit = useRef<{ key: string; at: number }>({ key: '', at: 0 })
  const [saveState, setSaveState] = useState<SaveState>('saved')
  const saveTimer = useRef<number | undefined>(undefined)
  const latest = useRef(project)
  latest.current = project

  /** Save now (returns when the backend has it). */
  const saveNow = useCallback(async () => {
    window.clearTimeout(saveTimer.current)
    setSaveState('saving')
    try {
      await studio.save(latest.current)
      setSaveState('saved')
    } catch {
      setSaveState('error')
    }
  }, [])

  /** Plan a save shortly after the last change. */
  const scheduleSave = useCallback(() => {
    setSaveState('unsaved')
    window.clearTimeout(saveTimer.current)
    saveTimer.current = window.setTimeout(saveNow, SAVE_DELAY)
  }, [saveNow])

  /**
   * Change the project. `mutate` edits a deep copy in place; `key` names the setting so quick
   * repeated changes (dragging a slider / crop box) become one undo step.
   */
  const update = useCallback((mutate: (draft: Project) => void, key = '') => {
    setProject((prev) => {
      const next = structuredClone(prev)
      mutate(next)
      const now = Date.now()
      const merge = key !== '' && key === lastEdit.current.key && now - lastEdit.current.at < MERGE_MS
      if (!merge) {
        past.current = [...past.current.slice(-MAX_HISTORY + 1), prev]
        future.current = []
      }
      lastEdit.current = { key, at: now }
      return next
    })
    scheduleSave()
  }, [scheduleSave])

  /** Replace the whole project (template / preset / import results) as one undo step. */
  const replace = useCallback((next: Project) => {
    setProject((prev) => {
      past.current = [...past.current.slice(-MAX_HISTORY + 1), prev]
      future.current = []
      lastEdit.current = { key: '', at: 0 }
      return next
    })
    scheduleSave()
  }, [scheduleSave])

  const undo = useCallback(() => {
    const prev = past.current.pop()
    if (!prev) return
    setProject((cur) => {
      future.current.push(cur)
      return prev
    })
    lastEdit.current = { key: '', at: 0 }
    scheduleSave()
  }, [scheduleSave])

  const redo = useCallback(() => {
    const next = future.current.pop()
    if (!next) return
    setProject((cur) => {
      past.current.push(cur)
      return next
    })
    lastEdit.current = { key: '', at: 0 }
    scheduleSave()
  }, [scheduleSave])

  // Save unsaved work when the editor closes / the tab is hidden
  useEffect(() => {
    const flush = () => {
      if (saveTimer.current) {
        window.clearTimeout(saveTimer.current)
        saveTimer.current = undefined
        void studio.save(latest.current)
      }
    }
    window.addEventListener('pagehide', flush)
    return () => {
      window.removeEventListener('pagehide', flush)
      flush()
    }
  }, [])

  return { project, update, replace, undo, redo, saveNow, saveState }
}
