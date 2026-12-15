import { Checkbox } from '@/components/ui/checkbox'
import { ink } from '@/components/ui/intents'
import { useSessionTabs } from '../tabs-store'

/** This browser's session tabs: whether the right-side session pane shows a multi-tab bar on desktop/tablet. */
export function SessionTabsSettings() {
  const enabled = useSessionTabs((s) => s.enabled)
  const setEnabled = useSessionTabs((s) => s.setEnabled)
  return (
    <section aria-labelledby="tab-settings" className="flex flex-col gap-2">
      <h2 id="tab-settings" className={ink.label}>
        Session tabs (this browser)
      </h2>
      <label className={`${ink.body} flex items-start gap-2`}>
        <Checkbox checked={enabled} onChange={(e) => setEnabled(e.target.checked)} aria-label="Open sessions in tabs" />
        <span>
          Open sessions in tabs{' '}
          <span className={ink.quiet}>
            · show a tab bar above the session pane on wide screens once two tabs are open (or one is pinned). Click replaces an unpinned
            tab; pinning a tab, middle-click, Cmd/Ctrl+click, or the row menu opens a new tab.
          </span>
        </span>
      </label>
    </section>
  )
}
