import { expect, test } from "@playwright/test"

const API_URL = "http://127.0.0.1:5000/api"

const MONTHS_GENITIVE = [
  "января",
  "февраля",
  "марта",
  "апреля",
  "мая",
  "июня",
  "июля",
  "августа",
  "сентября",
  "октября",
  "ноября",
  "декабря",
]

function dayButtonName(target: string): RegExp {
  const [year, month, day] = target.split("-")
  return new RegExp(`(^|\\D)${Number(day)} ${MONTHS_GENITIVE[Number(month) - 1]} ${year}`)
}

test("a guest booking appears in the owner's upcoming list", async ({ page, request }) => {
  const name = `Разбор ${Date.now()}`
  const createResponse = await request.post(`${API_URL}/owner/meeting-types`, {
    data: {
      name,
      description: "Короткий разбор проекта",
      durationMinutes: 30,
    },
  })
  expect(createResponse.status()).toBe(201)
  const meetingType = await createResponse.json()

  // The guest books the first slot of a mid-month weekday.
  await page.goto("/booking")
  const typeCard = page.locator("li").filter({
    has: page.getByRole("heading", { level: 3, name }),
  })
  await typeCard.getByRole("button", { name: "Выбрать" }).click()

  const bookingWindow = await (await request.get(`${API_URL}/booking-window`)).json()
  const target = bookingWindow.selectableDates.find((value) => {
    const day = Number(value.slice(8, 10))
    return day >= 3 && day <= 24
  })
  expect(target).toBeTruthy()
  await page.getByRole("button", { name: dayButtonName(target) }).click()

  const availabilityResponse = await request.get(
    `${API_URL}/meeting-types/${meetingType.id}/availability?date=${target}`,
  )
  const availability = await availabilityResponse.json()
  expect(availability.slots.length).toBeGreaterThan(0)

  const firstSlot = availability.slots[0]
  const slotLabel = `${firstSlot.start.slice(11, 16)}–${firstSlot.end.slice(11, 16)}`
  await page.getByRole("button", { name: slotLabel }).click()

  await page.getByLabel("Имя").fill("Иван Петров")
  await page.getByLabel("Email").fill("ivan@example.com")
  await page.getByRole("button", { name: "Забронировать" }).click()
  await expect(page.getByRole("heading", { level: 1, name: "Встреча забронирована" })).toBeVisible()

  // The owner finds the same meeting in the upcoming agenda.
  await page.goto("/")
  await page.getByRole("link", { name: "Вход для владельца" }).click()
  await page.getByRole("link", { name: "Предстоящие встречи" }).click()

  await expect(page.getByRole("heading", { level: 1, name: "Предстоящие встречи" })).toBeVisible()

  // Scope by the unique meeting type name: the shared backend keeps
  // bookings from earlier specs, so the guest name is not unique.
  const bookingCard = page.locator("li").filter({ hasText: name })
  await expect(bookingCard).toBeVisible()
  await expect(bookingCard.getByText(name, { exact: true })).toBeVisible()
  await expect(bookingCard.getByText("Иван Петров · ivan@example.com")).toBeVisible()
  await expect(bookingCard.getByText(slotLabel)).toBeVisible()
  await expect(
    page.getByText(`Время указано в часовом поясе ${availability.timeZone}`),
  ).toBeVisible()
})

test("deleting the type keeps its booking in the owner list", async ({ page, request }) => {
  const name = `Отзыв ${Date.now()}`
  const createResponse = await request.post(`${API_URL}/owner/meeting-types`, {
    data: {
      name,
      description: "Обратная связь по проекту",
      durationMinutes: 30,
    },
  })
  const meetingType = await createResponse.json()

  const bookingWindow = await (await request.get(`${API_URL}/booking-window`)).json()
  const target = bookingWindow.selectableDates.find((value) => {
    const day = Number(value.slice(8, 10))
    return day >= 3 && day <= 24
  })
  expect(target).toBeTruthy()

  const availability = await (
    await request.get(`${API_URL}/meeting-types/${meetingType.id}/availability?date=${target}`)
  ).json()
  expect(availability.slots.length).toBeGreaterThan(0)
  const firstSlot = availability.slots[0]
  const slotLabel = `${firstSlot.start.slice(11, 16)}–${firstSlot.end.slice(11, 16)}`

  const bookingResponse = await request.post(`${API_URL}/bookings`, {
    data: {
      meetingTypeId: meetingType.id,
      start: firstSlot.start,
      guestName: "Мария Сидорова",
      guestEmail: "maria@example.com",
    },
  })
  expect(bookingResponse.status()).toBe(201)

  // The owner removes the type after the meeting was booked.
  await page.goto("/owner/meeting-types")

  const typeCard = page.locator("li").filter({
    has: page.getByRole("heading", { level: 3, name }),
  })
  await typeCard.getByRole("button", { name: "Удалить" }).click()

  await expect(page.getByText(`Удалить тип встречи «${name}»?`)).toBeVisible()
  await page.getByRole("button", { name: "Удалить безвозвратно" }).click()

  await expect(page.getByText("Тип встречи удалён")).toBeVisible()
  await expect(page.getByText("Удалённые")).toBeVisible()
  await expect(typeCard.getByText("Удалён")).toBeVisible()

  // The booked meeting stays in the agenda and is marked as a removed type.
  await page.getByRole("link", { name: "Предстоящие встречи" }).click()

  // Scoped by the unique meeting type name, like the test above:
  // bookings from earlier specs share this backend too.
  const bookingCard = page.locator("li").filter({ hasText: name })
  await expect(bookingCard.getByText(name, { exact: true })).toBeVisible()
  await expect(bookingCard.getByText("Мария Сидорова · maria@example.com")).toBeVisible()
  await expect(bookingCard.getByText(slotLabel)).toBeVisible()
  await expect(bookingCard.getByText("Тип удалён")).toBeVisible()

  // The guest catalog no longer offers the removed type.
  await page.goto("/booking")
  await expect(page.getByRole("heading", { level: 3, name })).toBeHidden()

  const availabilityAfter = await request.get(
    `${API_URL}/meeting-types/${meetingType.id}/availability?date=${target}`,
  )
  expect(availabilityAfter.status()).toBe(404)
})
