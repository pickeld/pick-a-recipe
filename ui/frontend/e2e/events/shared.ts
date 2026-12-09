import type { Page } from '@playwright/test'

const PRESETS = {
  presets: [
    { key: 'shabbat_dinner', name: { en: 'Shabbat dinner', he: 'ארוחת ליל שבת' }, courses: ['starter', 'fish', 'soup', 'main', 'side', 'dessert'], note: null, expect: null },
    {
      key: 'pesach_seder', name: { en: 'Pesach seder', he: 'ליל הסדר' }, courses: ['starter', 'fish', 'soup', 'main', 'side', 'dessert'],
      note: { en: 'Check chametz: no dish or ingredient may contain chametz.', he: 'בדיקת חמץ: אף מנה ואף מרכיב לא יכילו חמץ.' }, expect: null,
    },
  ],
  courses: ['starter', 'fish', 'soup', 'main', 'side', 'salad', 'dessert', 'drinks', 'other'],
  limits: { guests: [1, 200], dishes: 40 },
}

// The server still sends kosher fields until it drops them; the page must ignore them.
const legacyKosher = (value: string) => ({ value, source: 'suggested', suggested: value })

const dish = (id: number, course: string, name: string, lentils: number | null) => ({
  id, recipe_id: `r${id}`, course, position: id, name, image_url: null, base_servings: 4, servings: 8, scaled: true,
  kosher: legacyKosher(course === 'main' ? 'meat' : course === 'dessert' ? 'dairy' : 'parve'),
  ingredients: lentils === null ? [] : [{ food: 'lentils', display_quantity: String(lentils), display_unit: 'g', notes: '', optional: false, section: '' }],
})

/** Event 1, a Pesach seder for `guests` with a roast, a cheesecake and a cake. */
export const seder = (guests = 8) => ({
  id: 1, name: 'Pesach seder', date: '2027-04-21', guests, preset: 'pesach_seder', courses: PRESETS.presets[1].courses,
  note: '', created_by: 'cook', created_at: '2026-12-04T10:00:00Z', updated_at: '2026-12-04T10:00:00Z',
  preview_guests: null,
  kosher_check: { conflict: true, suggested: true, expect: null, against_expect: [], meat: [2], dairy: [3], parve: [1], mixed: [], unknown: [4] },
  preset_info: { key: 'pesach_seder', name: PRESETS.presets[1].name, note: PRESETS.presets[1].note, expect: null },
  dishes: [
    dish(1, 'soup', 'Lentil soup', guests * 50),
    dish(2, 'main', 'Brisket', null),
    dish(3, 'dessert', 'Cheesecake', null),
    dish(4, 'dessert', 'Mystery cake', null),
  ],
})

export type Calls = { method: string; path: string; body: unknown }[]

/** The events API for one seder; returns every write the page makes. */
export async function stubEvents(page: Page): Promise<Calls> {
  const calls: Calls = []
  let guests = 8
  await page.route(/\/api\/kitchen\/events(\/.*)?$/, (route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    const body = request.postData() ? request.postDataJSON() : null
    if (request.method() !== 'GET') calls.push({ method: request.method(), path, body })
    if (path.endsWith('/events/presets')) return route.fulfill({ json: PRESETS })
    if (path.endsWith('/events') && request.method() === 'GET') {
      const { dishes, kosher_check, preset_info, preview_guests, ...rest } = seder(guests)
      void [kosher_check, preset_info, preview_guests]
      return route.fulfill({ json: { events: [{ ...rest, dish_count: dishes.length }] } })
    }
    if (path.endsWith('/events') && request.method() === 'POST') return route.fulfill({ status: 201, json: seder(guests) })
    if (path.endsWith('/events/1/shopping')) return route.fulfill({ json: { added: 5, recipes: 4, list_id: 1, groups: [], checked: [], excluded: [], aisles: [] } })
    if (path.endsWith('/events/1') && request.method() === 'PATCH') {
      guests = (body as { guests?: number }).guests ?? guests
      return route.fulfill({ json: seder(guests) })
    }
    if (path.endsWith('/events/1')) return route.fulfill({ json: seder(guests) })
    return route.fulfill({ status: 404, json: { error: 'Not found' } })
  })
  return calls
}
