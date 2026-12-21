/** Where the security history is: Settings › Security › History (`/settings/security/history`), of the first hub;
 *  `?incident=<id>` opens that incident's line. */
export const HISTORY_PAGE = { to: '/settings/$category/$page', params: { category: 'security', page: 'history' } } as const

/** The history's panel id (the settings registry's) and its group in the daemon's layout. */
export const HISTORY_PANEL = HISTORY_PAGE.params.page
export const SECURITY_GROUP = 'security.history'
