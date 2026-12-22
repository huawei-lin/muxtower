import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { CodeBlock } from '@/components/ui/code-block'
import { ink } from '@/components/ui/intents'
import type { ConnectionStep } from '@/lib/api/types'

function StepLine({ step }: { step: ConnectionStep }) {
  return (
    <>
      {step.text}
      {step.command ? (
        <CodeBlock snippet copyLabel={`Copy ${step.command}`}>
          {step.command}
        </CodeBlock>
      ) : null}
    </>
  )
}

/** Steps shown at once, one below the other. */
export const StepLines = ({ steps }: { steps: ConnectionStep[] }) =>
  steps.map((step) => (
    <div key={step.text} className={ink.body}>
      <StepLine step={step} />
    </div>
  ))

/** "How to turn it off": what the owner does themselves, as the daemon words it, opened by its button. */
export function Steps({ steps, primary = false }: { steps: ConnectionStep[]; primary?: boolean }) {
  const [open, setOpen] = useState(false)
  if (!steps.length) return null
  return (
    <div className="flex min-w-0 flex-col gap-2">
      <Button size="sm" variant={primary ? 'outline' : 'ghost'} className="self-start" aria-expanded={open} onClick={() => setOpen(!open)}>
        How to turn it off
      </Button>
      {open ? (
        <ol className="flex min-w-0 list-decimal flex-col gap-2 pl-6">
          {steps.map((step) => (
            <li key={step.text} className={ink.body}>
              <StepLine step={step} />
            </li>
          ))}
        </ol>
      ) : null}
    </div>
  )
}
