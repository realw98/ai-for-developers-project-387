import { afterEach, beforeAll, describe, expect, it, vi } from "vitest"
import { render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router"

import { client } from "@/generated/client.gen"
import type { OwnerBooking } from "@/generated/types.gen"
import { OwnerBookingsPage } from "@/pages/owner-bookings-page"

const jsonResponse = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  })

const booking = (overrides: Partial<OwnerBooking> = {}): OwnerBooking => ({
  id: 1,
  guestName: "Иван Петров",
  guestEmail: "ivan@example.com",
  meetingTypeId: 1,
  meetingTypeName: "Знакомственный звонок",
  meetingTypeStatus: "active",
  start: "2026-12-11T09:00:00+03:00",
  end: "2026-12-11T09:30:00+03:00",
  timeZone: "Europe/Moscow",
  ...overrides,
})

const bookingResponse = (bookings: OwnerBooking[], allBookings: OwnerBooking[] = bookings) => ({
  bookings,
  meetingTypes: [
    ...new Map(
      allBookings.map((entry) => [
        entry.meetingTypeId,
        {
          id: entry.meetingTypeId,
          name: entry.meetingTypeName,
          status: entry.meetingTypeStatus,
        },
      ]),
    ).values(),
  ],
})

function stubFetch(handler: () => Response) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => handler()),
  )
}

function fetchUrl(input: RequestInfo | URL) {
  return input instanceof Request ? input.url : String(input)
}

function renderPage() {
  return render(
    <MemoryRouter>
      <OwnerBookingsPage />
    </MemoryRouter>,
  )
}

describe("owner bookings page", () => {
  beforeAll(() => {
    client.setConfig({ baseUrl: "http://localhost/api" })
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it("shows a loading skeleton before the list is ready", async () => {
    let releaseList: () => void = () => {}
    const gate = new Promise<void>((resolve) => {
      releaseList = resolve
    })
    const fetchMock = vi.fn(async () => {
      await gate
      return jsonResponse(bookingResponse([]))
    })
    vi.stubGlobal("fetch", fetchMock)
    renderPage()

    expect(screen.getByRole("status")).toBeInTheDocument()

    await waitFor(() => expect(fetchMock).toHaveBeenCalled())
    releaseList()

    await waitFor(() => expect(screen.getByText("Нет предстоящих встреч")).toBeInTheDocument())
  })

  it("shows the agenda grouped by date with guest data and timezone", async () => {
    stubFetch(() =>
      jsonResponse(
        bookingResponse([
          booking({ id: 1, start: "2026-12-11T09:00:00+03:00", end: "2026-12-11T09:30:00+03:00" }),
          booking({
            id: 2,
            guestName: "Анна Смирнова",
            guestEmail: "anna@example.com",
            meetingTypeId: 2,
            meetingTypeName: "Консультация",
            start: "2026-12-11T12:00:00+03:00",
            end: "2026-12-11T13:00:00+03:00",
          }),
          booking({
            id: 3,
            guestName: "Ольга Иванова",
            guestEmail: "olga@example.com",
            meetingTypeName: "Разбор кода",
            meetingTypeStatus: "removed",
            start: "2026-12-14T10:00:00+03:00",
            end: "2026-12-14T10:45:00+03:00",
          }),
        ]),
      ),
    )
    renderPage()

    expect(await screen.findByText("11 декабря, пятница")).toBeInTheDocument()
    expect(screen.getByText("14 декабря, понедельник")).toBeInTheDocument()

    expect(screen.getByText("09:00–09:30")).toBeInTheDocument()
    expect(screen.getByText("12:00–13:00")).toBeInTheDocument()
    expect(screen.getByText("10:00–10:45")).toBeInTheDocument()

    expect(screen.getByText("Знакомственный звонок")).toBeInTheDocument()
    expect(screen.getByRole("heading", { name: "Консультация" })).toBeInTheDocument()
    expect(screen.getByRole("heading", { name: "Разбор кода" })).toBeInTheDocument()

    expect(screen.getByText("Иван Петров · ivan@example.com")).toBeInTheDocument()
    expect(screen.getByText("Анна Смирнова · anna@example.com")).toBeInTheDocument()
    expect(screen.getByText("Ольга Иванова · olga@example.com")).toBeInTheDocument()

    expect(screen.getByText("Тип удалён")).toBeInTheDocument()
    expect(screen.getByText("Время указано в часовом поясе Europe/Moscow")).toBeInTheDocument()
  })

  it("shows an empty state without links when there are no bookings", async () => {
    stubFetch(() => jsonResponse(bookingResponse([])))
    renderPage()

    expect(await screen.findByText("Нет предстоящих встреч")).toBeInTheDocument()
    const emptySection = screen.getByText("Нет предстоящих встреч").closest("section")
    expect(emptySection).not.toBeNull()
    expect(emptySection?.querySelector("a")).toBeNull()
  })

  it("shows a load error and retries on demand", async () => {
    const user = userEvent.setup()
    let failures = 1
    stubFetch(() => {
      if (failures > 0) {
        failures -= 1
        return new Response("boom", { status: 500 })
      }
      return jsonResponse(bookingResponse([booking()]))
    })
    renderPage()

    expect(await screen.findByText("Не удалось загрузить встречи")).toBeInTheDocument()

    await user.click(screen.getByRole("button", { name: "Повторить" }))

    expect(
      await screen.findByRole("heading", { name: "Знакомственный звонок" }),
    ).toBeInTheDocument()
  })

  it("debounces guest search, applies type immediately, and can clear both filters", async () => {
    const user = userEvent.setup()
    const requests: string[] = []
    const allBookings = [
      booking(),
      booking({
        id: 2,
        meetingTypeId: 2,
        meetingTypeName: "Удалённый тип",
        meetingTypeStatus: "removed",
        guestName: "Анна Смирнова",
      }),
    ]
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = fetchUrl(input)
        requests.push(url)
        return jsonResponse(bookingResponse(allBookings))
      }),
    )
    renderPage()

    expect(
      await screen.findByRole("option", { name: "Удалённый тип (тип удалён)" }),
    ).toBeInTheDocument()
    const initialRequestCount = requests.length

    await user.type(screen.getByRole("searchbox", { name: "Имя гостя" }), "Анна")
    expect(requests).toHaveLength(initialRequestCount)

    await waitFor(() =>
      expect(
        requests.some(
          (url) => new URL(url, "http://localhost").searchParams.get("guestName") === "Анна",
        ),
      ).toBe(true),
    )

    await user.selectOptions(screen.getByRole("combobox", { name: "Тип встречи" }), "2")
    expect(
      requests.some(
        (url) => new URL(url, "http://localhost").searchParams.get("meetingTypeId") === "2",
      ),
    ).toBe(true)

    await user.click(screen.getByRole("button", { name: "Очистить фильтры" }))
    expect(await screen.findByText("Анна Смирнова · ivan@example.com")).toBeInTheDocument()
    expect((screen.getByRole("searchbox", { name: "Имя гостя" }) as HTMLInputElement).value).toBe(
      "",
    )
    expect((screen.getByRole("combobox", { name: "Тип встречи" }) as HTMLSelectElement).value).toBe(
      "",
    )
  })

  it("distinguishes no filtered matches from no upcoming bookings", async () => {
    const user = userEvent.setup()
    const allBookings = [booking()]
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const filtered = new URL(fetchUrl(input), "http://localhost").search !== ""
        return jsonResponse(bookingResponse(filtered ? [] : allBookings, allBookings))
      }),
    )
    renderPage()

    const typeFilter = await screen.findByRole("combobox", { name: "Тип встречи" })
    await user.selectOptions(typeFilter, "1")

    expect(await screen.findByText("Нет встреч по заданным фильтрам")).toBeInTheDocument()
    expect(screen.getAllByRole("button", { name: "Очистить фильтры" })).toHaveLength(1)
    await user.click(screen.getAllByRole("button", { name: "Очистить фильтры" })[0])
    expect(
      await screen.findByRole("heading", { name: "Знакомственный звонок" }),
    ).toBeInTheDocument()
  })
})
