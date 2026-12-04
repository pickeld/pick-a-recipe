/** The shopping list as plain text for a share sheet. No DOM, no React. */
import { formatAmount } from './kitchen-format.ts'
import type { ShoppingPayload } from './kitchen.ts'

/**
 * One block per aisle, in the order the shopping page shows them, with the items
 * still to buy: checked items and those marked "have it" are left out. Labels
 * come from the caller, so the text follows the interface language.
 */
export function shoppingListText(
  groups: ShoppingPayload['groups'],
  { title, aisle }: { title: string; aisle: (key: string) => string },
): string {
  const blocks: string[] = []
  for (const group of groups) {
    const lines = group.items
      .filter((item) => !item.checked && !item.excluded && item.food.trim())
      .map((item) => {
        const amount = formatAmount(item.quantity, item.unit)
        const qty = amount ? `${amount}${item.unit ? ` ${item.unit}` : ''} ` : ''
        return `- ${qty}${item.food.trim()}${item.note ? ` (${item.note})` : ''}`
      })
    if (lines.length) blocks.push([`${aisle(group.aisle)}:`, ...lines].join('\n'))
  }
  return blocks.length ? [title, ...blocks].join('\n\n') : ''
}
