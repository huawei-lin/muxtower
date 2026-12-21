import { createRoot } from 'react-dom/client'
import { ConversationView } from '@/features/conversation/components/conversation-view'
import { useTeamOpen } from '@/features/conversation/team-open'
import { prompt, reply, teamTask } from '@/demo/scenes/session'
import '@/styles/tokens.css'

// The header scrolls out of the rendered range. Leave enough ordinary rows on both
// sides that jumping to the end or hitting the scroll limit cannot mask a bad fold.
const mode = new URLSearchParams(location.search)
const live = mode.has('live')
const ordinary = (start: number) => Array.from({ length: 56 }, (_, i) => prompt(start + i, { text: 'Review page ' + i }))
const group = Array.from({ length: 48 }, (_, i) =>
  teamTask(
    i + 57,
    { name: 'Docs', role: 'reviewer', id: 'docs' },
    {
      text: i === 47 ? 'Check the launch notes.\n'.repeat(32) : 'Review section ' + i,
    },
  ),
)
const items = [...ordinary(1), ...group, ...(live ? [] : [reply(105, { text: 'Ready for publication.' }), ...ordinary(106)])]
if (!mode.has('warm') && !mode.has('search')) useTeamOpen.getState().set('g57', true)
const root = createRoot(document.getElementById('root')!)
root.render(<ConversationView focus={mode.has('search') ? 104 : undefined} items={items} working={live} />)
if (live)
  window.addEventListener('append-reply', () => {
    root.render(<ConversationView items={[...items, reply(105, { text: 'Finished.' })]} />)
  })
