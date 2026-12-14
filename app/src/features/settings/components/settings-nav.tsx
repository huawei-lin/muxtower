import { Link } from '@tanstack/react-router'
import { SettingGroup } from '@/components/ui/setting-group'
import { SettingLink } from '@/components/ui/setting-link'
import { navItemClass } from '@/components/ui/nav'
import type { PageCategory } from '../model/page-model'

/** The categories beside the page (from `md`): a link each, the open one marked. */
export function SettingsNav({ categories }: { categories: PageCategory[] }) {
  return (
    <nav aria-label="Settings" className="flex w-52 shrink-0 flex-col gap-0.5">
      {categories.map((c) => (
        <Link key={c.id} to="/settings/$category" params={{ category: c.id }} className={navItemClass}>
          {c.title}
        </Link>
      ))}
    </nav>
  )
}

/** The settings' home on a phone: the categories, a row each with what it holds. */
export function SettingsHome({ categories }: { categories: PageCategory[] }) {
  return (
    <SettingGroup title="Settings">
      {categories.map((c) => (
        <SettingLink
          key={c.id}
          label={c.title}
          value={c.help}
          link={<Link to="/settings/$category" params={{ category: c.id }} aria-label={c.title} />}
        />
      ))}
    </SettingGroup>
  )
}
