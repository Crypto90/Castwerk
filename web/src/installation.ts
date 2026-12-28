let current = ''

/** The server says which installation this is. The ID changes with every restore, because the same numbers mean other posts and
 *  files then. So nothing that this tab still holds may survive it, and neither may it be there for the next person who signs in.
 *  Returns false when the page starts anew. */
export function settle(id = '', person = 0): boolean {
  const now = Object.entries({ 'castwerk-installation': id, 'castwerk-person': String(person || '') }).filter(([, value]) => value)
  if (now.some(([key, value]) => (sessionStorage.getItem(key) ?? value) !== value)) {
    sessionStorage.clear() // unsaved posts and designs
    location.reload()
    return false
  }
  now.forEach(([key, value]) => sessionStorage.setItem(key, value))
  current = id
  return true
}

/** The browser keeps files for a day, so their address has to be another one after a restore. */
export const fileAddress = (id: number, kind: 'file' | 'thumb') => `/api/media/${id}/${kind}?${current}`
