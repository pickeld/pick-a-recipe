/** The name the server gives the list it creates itself (DEFAULT_LIST_NAME in kitchen/shopping.py). */
export const DEFAULT_LIST_NAME = 'Shopping list'

/** What a list is called on screen: the server's own default name reads in the page language, any other name is the user's. */
export function listName(name: string, defaultName: string): string {
  return name === DEFAULT_LIST_NAME ? defaultName : name
}
