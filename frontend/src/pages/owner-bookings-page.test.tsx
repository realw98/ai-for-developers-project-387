import { afterEach, beforeAll, describe, expect, it, vi } from "vitest"
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react"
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

function stubFetch(handler: () => Response) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => handler()),
  )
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
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  it("shows a loading skeleton before the list is ready", async () => {
    let releaseList: () => void = () => {}
    const gate = new Promise<void>((resolve) => {
      releaseList = resolve
    })
    const fetchMock = vi.fn(async () => {
      await gate
      return jsonResponse([])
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
      jsonResponse([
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
    )
    renderPage()

    expect(await screen.findByText("11 декабря, пятница")).toBeInTheDocument()
    expect(screen.getByText("14 декабря, понедельник")).toBeInTheDocument()

    expect(screen.getByText("09:00–09:30")).toBeInTheDocument()
    expect(screen.getByText("12:00–13:00")).toBeInTheDocument()
    expect(screen.getByText("10:00–10:45")).toBeInTheDocument()

    expect(screen.getByText("Знакомственный звонок")).toBeInTheDocument()
    expect(screen.getByText("Консультация")).toBeInTheDocument()
    expect(screen.getByText("Разбор кода")).toBeInTheDocument()

    expect(screen.getByText("Иван Петров · ivan@example.com")).toBeInTheDocument()
    expect(screen.getByText("Анна Смирнова · anna@example.com")).toBeInTheDocument()
    expect(screen.getByText("Ольга Иванова · olga@example.com")).toBeInTheDocument()

    expect(screen.getByText("Тип удалён")).toBeInTheDocument()
    expect(screen.getByText("Время указано в часовом поясе Europe/Moscow")).toBeInTheDocument()
  })

  it("shows an empty state without links when there are no bookings", async () => {
    stubFetch(() => jsonResponse([]))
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
      return jsonResponse([booking()])
    })
    renderPage()

    expect(await screen.findByText("Не удалось загрузить встречи")).toBeInTheDocument()

    await user.click(screen.getByRole("button", { name: "Повторить" }))

    expect(await screen.findByText("Знакомственный звонок")).toBeInTheDocument()
  })

  it("shows a guest name search input", async () => {
    stubFetch(() => jsonResponse([]))
    renderPage()

    expect(screen.getByLabelText("Поиск по имени гостя")).toBeInTheDocument()
    expect(await screen.findByText("Нет предстоящих встреч")).toBeInTheDocument()
  })

  it("refetches with the guest name about 300ms after the last keystroke", async () => {
    vi.useFakeTimers()
    const fetchMock = vi.fn(async (input: Request) => {
      // The stub stands in for the server: a request without the
      // guestName parameter returns the full list, a filtered one
      // returns only the matching guest.
      const url = new URL(input.url)
      if (url.searchParams.get("guestName") === null) {
        return jsonResponse([booking()])
      }
      return jsonResponse([booking({ guestName: "Анна Смирнова", guestEmail: "anna@example.com" })])
    })
    vi.stubGlobal("fetch", fetchMock)
    renderPage()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })
    expect(screen.getByText("Иван Петров · ivan@example.com")).toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledTimes(1)

    // Keystrokes are simulated with fireEvent.change per character:
    // awaiting userEvent under fake timers hangs, because
    // @testing-library/react's asyncWrapper only drains its trailing
    // setTimeout(0) through the jest global, which vitest does not
    // provide.
    const searchInput = screen.getByLabelText("Поиск по имени гостя")
    for (const value of ["А", "Ан", "Анн", "Анна"]) {
      fireEvent.change(searchInput, { target: { value } })
    }

    // Keystrokes alone do not fire a new request.
    expect(fetchMock).toHaveBeenCalledTimes(1)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(299)
    })
    expect(fetchMock).toHaveBeenCalledTimes(1)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1)
    })
    expect(fetchMock).toHaveBeenCalledTimes(2)
    const searchRequest = fetchMock.mock.calls[1][0] as Request
    expect(new URL(searchRequest.url).searchParams.get("guestName")).toBe("Анна")

    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })
    expect(screen.getByText("Анна Смирнова · anna@example.com")).toBeInTheDocument()
    expect(screen.queryByText("Иван Петров · ivan@example.com")).not.toBeInTheDocument()
  })
})
