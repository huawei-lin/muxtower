import { Link } from '@tanstack/react-router'
import { SettingGroup } from '@/components/ui/setting-group'
import { SettingLink } from '@/components/ui/setting-link'
import { navItemClass } from '@/components/ui/nav'
import type { PageCategory } from '../model/page-model'
import { SETTINGS_SLIDE } from '../model/slide'
import { SettingsSearch } from './settings-search'

/** The categories beside the page (from `md`), under the search: a link each, the open one marked. */
export function SettingsNav({ categories }: { categories: PageCategory[] }) {
  return (
    <div className="flex w-52 shrink-0 flex-col">
      <SettingsSearch categories={categories}>
        <nav aria-label="Settings" className="flex flex-col gap-0.5">
          {categories.map((c) => (
            <Link key={c.id} to="/settings/$category" params={{ category: c.id }} viewTransition={SETTINGS_SLIDE} className={navItemClass}>
              {c.title}
            </Link>
          ))}
        </nav>
      </SettingsSearch>
    </div>
  )
}

/** The settings' home on a phone: the search, then the categories, a row each with what it holds. */
export function SettingsHome({ categories }: { categories: PageCategory[] }) {
  return (
    <SettingsSearch categories={categories}>
      <SettingGroup title="Settings">
        {categories.map((c) => (
          <SettingLink
            key={c.id}
            label={c.title}
            value={c.help}
            link={<Link to="/settings/$category" params={{ category: c.id }} viewTransition={SETTINGS_SLIDE} aria-label={c.title} />}
          />
        ))}
      </SettingGroup>
    </SettingsSearch>
  )
}
