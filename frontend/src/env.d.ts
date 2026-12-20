interface ImportMetaEnv {
  /** "1" makes a development server use the search mock instead of POST /api/search. */
  readonly VITE_SEARCH_MOCK?: string
  /** "1" makes a development server use the admin mock instead of the /api/admin routes. */
  readonly VITE_ADMIN_MOCK?: string
  /** "1" makes a development server use the chat mock instead of POST /api/chat. */
  readonly VITE_CHAT_MOCK?: string
}
