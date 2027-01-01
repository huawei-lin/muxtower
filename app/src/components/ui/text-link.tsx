import type { AnchorHTMLAttributes } from 'react'
import { cn } from '@/lib/cn'
import { useExternalLinkProps } from '@/lib/external-links'

/** A link in running text, to another site or a file (a route uses the router's Link). */
export function TextLink({ className, href, target, ...props }: AnchorHTMLAttributes<HTMLAnchorElement>) {
  const resolved = useExternalLinkProps(href, target)
  return <a className={cn('font-medium underline hover:text-accent', className)} {...props} href={resolved.href} target={resolved.target} />
}
