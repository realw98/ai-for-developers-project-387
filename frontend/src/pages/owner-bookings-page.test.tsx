import { afterEach, beforeAll, describe, expect, it, vi } from "vitest"
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router"

import { client } from "@/generated/client.gen"
import type { OwnerBooking, OwnerMeetingType } from "@/generated/types.gen"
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

const meetingType = (overrides: Partial<OwnerMeetingType> = {}): OwnerMeetingType => ({
  id: 1,
  name: "Знакомственный звонок",
  description: "Первая встреча для знакомства",
  durationMinutes: 30,
  status: "active",
  ...overrides,
})

const envelope = (body: { bookings?: OwnerBooking[]; meetingTypes?: OwnerMeetingType[] } = {}) => ({
  bookings: body.bookings ?? [],
  meetingTypes: body.meetingTypes ?? [],
})

type RequestHandler = (options: { url: string }) => Response | Promise<Response>

function stubFetch(handler: RequestHandler) {
  const fetchMock = vi.fn(async (input: Request) => handler({ url: input.url }))
  vi.stubGlobal("fetch", fetchMock)
  return fetchMock
}

function requestParams(fetchMock: ReturnType<typeof vi.fn>, callIndex: number) {
  const request = fetchMock.mock.calls[callIndex][0] as Request
  return new URL(request.url).searchParams
}

function renderPage() {
  return render(
    <MemoryRouter>
      <OwnerBookingsPage />
    </MemoryRouter>,
  )
}

function deferredResponse() {
  let resolve: (response: Response) => void = () => {}
  const promise = new Promise<Response>((res) => {
    resolve = res
  })
  return { promise, resolve }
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
      return jsonResponse(envelope())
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
        envelope({
          bookings: [
            booking({
              id: 1,
              start: "2026-12-11T09:00:00+03:00",
              end: "2026-12-11T09:30:00+03:00",
            }),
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
          ],
          meetingTypes: [
            meetingType(),
            meetingType({ id: 2, name: "Консультация", durationMinutes: 60 }),
            meetingType({ id: 3, name: "Разбор кода", status: "removed" }),
          ],
        }),
      ),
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
    stubFetch(() => jsonResponse(envelope()))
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
      return jsonResponse(envelope({ bookings: [booking()] }))
    })
    renderPage()

    expect(await screen.findByText("Не удалось загрузить встречи")).toBeInTheDocument()

    await user.click(screen.getByRole("button", { name: "Повторить" }))

    expect(await screen.findByText("Знакомственный звонок")).toBeInTheDocument()
  })

  it("shows a guest name search input", async () => {
    stubFetch(() => jsonResponse(envelope()))
    renderPage()

    expect(screen.getByLabelText("Поиск по имени гостя")).toBeInTheDocument()
    expect(await screen.findByText("Нет предстоящих встреч")).toBeInTheDocument()
  })

  it("shows the type filter with options from the response, marking removed types", async () => {
    const user = userEvent.setup()
    stubFetch(() =>
      jsonResponse(
        envelope({
          meetingTypes: [
            meetingType(),
            meetingType({ id: 2, name: "Разбор кода", status: "removed" }),
          ],
        }),
      ),
    )
    renderPage()

    const typeFilter = await screen.findByLabelText("Тип встречи")
    expect(typeFilter).toHaveTextContent("Все типы")

    await user.click(typeFilter)

    expect(await screen.findByRole("option", { name: "Все типы" })).toBeInTheDocument()
    expect(await screen.findByRole("option", { name: "Знакомственный звонок" })).toBeInTheDocument()
    const removedOption = await screen.findByRole("option", { name: /Разбор кода/ })
    expect(removedOption).toHaveTextContent("Тип удалён")
  })

  it("refetches immediately with the selected type id", async () => {
    const user = userEvent.setup()
    const options = [
      meetingType(),
      meetingType({ id: 2, name: "Консультация", durationMinutes: 60 }),
    ]
    const annaBooking = booking({
      id: 2,
      guestName: "Анна Смирнова",
      guestEmail: "anna@example.com",
      meetingTypeId: 2,
      meetingTypeName: "Консультация",
      start: "2026-12-11T12:00:00+03:00",
      end: "2026-12-11T13:00:00+03:00",
    })
    const fetchMock = stubFetch(({ url }) => {
      const params = new URL(url).searchParams
      if (params.get("meetingTypeId") === "2") {
        return jsonResponse(envelope({ bookings: [annaBooking], meetingTypes: options }))
      }
      return jsonResponse(envelope({ bookings: [booking(), annaBooking], meetingTypes: options }))
    })
    renderPage()

    expect(await screen.findByText("Иван Петров · ivan@example.com")).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Сбросить фильтры" })).not.toBeInTheDocument()

    await user.click(screen.getByLabelText("Тип встречи"))
    await user.click(await screen.findByRole("option", { name: "Консультация" }))

    // The type selection applies without any debounce: the request
    // leaves as soon as the option is picked.
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(requestParams(fetchMock, 1).get("meetingTypeId")).toBe("2")
    expect(screen.getByLabelText("Тип встречи")).toHaveTextContent("Консультация")
    expect(screen.getByRole("button", { name: "Сбросить фильтры" })).toBeInTheDocument()

    expect(await screen.findByText("Анна Смирнова · anna@example.com")).toBeInTheDocument()
    expect(screen.queryByText("Иван Петров · ivan@example.com")).not.toBeInTheDocument()
  })

  it("combines the guest name and the type filter in one request", async () => {
    const user = userEvent.setup()
    const options = [
      meetingType(),
      meetingType({ id: 2, name: "Консультация", durationMinutes: 60 }),
    ]
    const annaBooking = booking({
      id: 2,
      guestName: "Анна Смирнова",
      guestEmail: "anna@example.com",
      meetingTypeId: 2,
      meetingTypeName: "Консультация",
      start: "2026-12-11T12:00:00+03:00",
      end: "2026-12-11T13:00:00+03:00",
    })
    const fetchMock = stubFetch(({ url }) => {
      const params = new URL(url).searchParams
      if (params.get("guestName") === "Анна" && params.get("meetingTypeId") === "2") {
        return jsonResponse(envelope({ bookings: [annaBooking], meetingTypes: options }))
      }
      return jsonResponse(envelope({ bookings: [booking(), annaBooking], meetingTypes: options }))
    })
    renderPage()

    await screen.findByText("Иван Петров · ivan@example.com")
    await user.type(screen.getByLabelText("Поиск по имени гостя"), "Анна")

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2))
    expect(requestParams(fetchMock, 1).get("guestName")).toBe("Анна")

    await user.click(screen.getByLabelText("Тип встречи"))
    await user.click(await screen.findByRole("option", { name: "Консультация" }))

    expect(fetchMock).toHaveBeenCalledTimes(3)
    const combinedParams = requestParams(fetchMock, 2)
    expect(combinedParams.get("guestName")).toBe("Анна")
    expect(combinedParams.get("meetingTypeId")).toBe("2")

    expect(await screen.findByText("Анна Смирнова · anna@example.com")).toBeInTheDocument()
    expect(screen.queryByText("Иван Петров · ivan@example.com")).not.toBeInTheDocument()
  })

  it("keeps the newest filter result when a stale response resolves last", async () => {
    const user = userEvent.setup()
    const options = [
      meetingType(),
      meetingType({ id: 2, name: "Консультация", durationMinutes: 60 }),
    ]
    const annaBooking = booking({
      id: 2,
      guestName: "Анна Смирнова",
      guestEmail: "anna@example.com",
      meetingTypeId: 2,
      meetingTypeName: "Консультация",
      start: "2026-12-11T12:00:00+03:00",
      end: "2026-12-11T13:00:00+03:00",
    })
    const staleNameResponses: ReturnType<typeof deferredResponse>[] = []
    const fetchMock = vi.fn(async (input: Request) => {
      const params = new URL(input.url).searchParams
      // The unfiltered list answers right away so the page becomes ready.
      if (params.get("guestName") === null && params.get("meetingTypeId") === null) {
        return jsonResponse(envelope({ bookings: [booking(), annaBooking], meetingTypes: options }))
      }
      // The name-only request stays in flight while the owner picks a type.
      if (params.get("meetingTypeId") === null) {
        const deferred = deferredResponse()
        staleNameResponses.push(deferred)
        return deferred.promise
      }
      return jsonResponse(envelope({ bookings: [annaBooking], meetingTypes: options }))
    })
    vi.stubGlobal("fetch", fetchMock)
    renderPage()

    expect(await screen.findByText("Иван Петров · ivan@example.com")).toBeInTheDocument()

    await user.type(screen.getByLabelText("Поиск по имени гостя"), "Анна")
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2))

    await user.click(screen.getByLabelText("Тип встречи"))
    await user.click(await screen.findByRole("option", { name: "Консультация" }))

    expect(await screen.findByText("Анна Смирнова · anna@example.com")).toBeInTheDocument()
    expect(screen.queryByText("Иван Петров · ivan@example.com")).not.toBeInTheDocument()

    // The stale name-only response lands after the newer combined one and
    // must not overwrite the list matching the applied filters.
    await act(async () => {
      staleNameResponses[0].resolve(
        jsonResponse(envelope({ bookings: [booking()], meetingTypes: options })),
      )
      await new Promise((resolve) => setTimeout(resolve, 0))
    })

    expect(screen.getByText("Анна Смирнова · anna@example.com")).toBeInTheDocument()
    expect(screen.queryByText("Иван Петров · ivan@example.com")).not.toBeInTheDocument()
  })

  it("resets the name and the type filters in one action", async () => {
    const user = userEvent.setup()
    const options = [
      meetingType(),
      meetingType({ id: 2, name: "Консультация", durationMinutes: 60 }),
    ]
    const annaBooking = booking({
      id: 2,
      guestName: "Анна Смирнова",
      guestEmail: "anna@example.com",
      meetingTypeId: 2,
      meetingTypeName: "Консультация",
      start: "2026-12-11T12:00:00+03:00",
      end: "2026-12-11T13:00:00+03:00",
    })
    const fetchMock = stubFetch(({ url }) => {
      const params = new URL(url).searchParams
      if (params.get("guestName") === null && params.get("meetingTypeId") === null) {
        return jsonResponse(envelope({ bookings: [booking(), annaBooking], meetingTypes: options }))
      }
      return jsonResponse(envelope({ bookings: [annaBooking], meetingTypes: options }))
    })
    renderPage()

    await screen.findByText("Иван Петров · ivan@example.com")
    await user.type(screen.getByLabelText("Поиск по имени гостя"), "Анна")
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2))

    await user.click(screen.getByLabelText("Тип встречи"))
    await user.click(await screen.findByRole("option", { name: "Консультация" }))
    expect(fetchMock).toHaveBeenCalledTimes(3)

    await user.click(screen.getByRole("button", { name: "Сбросить фильтры" }))

    // The single action reloads the unfiltered list at once.
    expect(fetchMock).toHaveBeenCalledTimes(4)
    expect(requestParams(fetchMock, 3).toString()).toBe("")
    expect(screen.getByLabelText("Поиск по имени гостя")).toHaveValue("")
    expect(screen.getByLabelText("Тип встречи")).toHaveTextContent("Все типы")

    expect(await screen.findByText("Иван Петров · ivan@example.com")).toBeInTheDocument()
    expect(screen.getByText("Анна Смирнова · anna@example.com")).toBeInTheDocument()

    // The name debounce catching up with the cleared input must not
    // repeat the reset request.
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 400))
    })
    expect(fetchMock).toHaveBeenCalledTimes(4)
    expect(screen.queryByRole("button", { name: "Сбросить фильтры" })).not.toBeInTheDocument()
  })

  it("shows a distinct empty state when filters match nothing and resets from it", async () => {
    const user = userEvent.setup()
    const options = [meetingType()]
    const fetchMock = stubFetch(({ url }) => {
      const params = new URL(url).searchParams
      if (params.get("guestName") === null && params.get("meetingTypeId") === null) {
        return jsonResponse(envelope({ bookings: [booking()], meetingTypes: options }))
      }
      return jsonResponse(envelope({ bookings: [], meetingTypes: options }))
    })
    renderPage()

    expect(await screen.findByText("Иван Петров · ivan@example.com")).toBeInTheDocument()

    await user.type(screen.getByLabelText("Поиск по имени гостя"), "Нет такого гостя")
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2))

    expect(await screen.findByText("Ничего не найдено")).toBeInTheDocument()
    expect(screen.queryByText("Нет предстоящих встреч")).not.toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Сбросить фильтры" })).toBeInTheDocument()

    await user.click(screen.getByRole("button", { name: "Сбросить фильтры" }))

    expect(await screen.findByText("Иван Петров · ivan@example.com")).toBeInTheDocument()
    expect(screen.queryByText("Ничего не найдено")).not.toBeInTheDocument()
  })

  it("keeps the no-bookings state even while a filter is active", async () => {
    const user = userEvent.setup()
    const fetchMock = stubFetch(() => jsonResponse(envelope()))
    renderPage()

    expect(await screen.findByText("Нет предстоящих встреч")).toBeInTheDocument()

    await user.type(screen.getByLabelText("Поиск по имени гостя"), "Нет такого гостя")
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2))

    // Zero bookings and zero options means the upcoming list itself is
    // empty, so the plain no-bookings state stays even with an active
    // filter instead of the "nothing matched" one.
    expect(screen.getByText("Нет предстоящих встреч")).toBeInTheDocument()
    expect(screen.queryByText("Ничего не найдено")).not.toBeInTheDocument()

    // The reset stays reachable from this state and reloads the
    // unfiltered list.
    await user.click(screen.getByRole("button", { name: "Сбросить фильтры" }))
    expect(fetchMock).toHaveBeenCalledTimes(3)
    expect(requestParams(fetchMock, 2).toString()).toBe("")
    expect(await screen.findByText("Нет предстоящих встреч")).toBeInTheDocument()
  })

  it("treats a whitespace-only name as no name filter", async () => {
    const user = userEvent.setup()
    const fetchMock = stubFetch(() => jsonResponse(envelope({ bookings: [booking()] })))
    renderPage()

    expect(await screen.findByText("Иван Петров · ivan@example.com")).toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledTimes(1)

    // Spaces alone never become an active filter or a request parameter.
    await user.type(screen.getByLabelText("Поиск по имени гостя"), "   ")
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 400))
    })

    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole("button", { name: "Сбросить фильтры" })).not.toBeInTheDocument()
    expect(screen.getByText("Иван Петров · ivan@example.com")).toBeInTheDocument()

    // A name surrounded by whitespace is sent trimmed.
    await user.type(screen.getByLabelText("Поиск по имени гостя"), "  Анна  ")
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2))
    expect(requestParams(fetchMock, 1).get("guestName")).toBe("Анна")
    expect(screen.getByRole("button", { name: "Сбросить фильтры" })).toBeInTheDocument()
  })

  it("refetches with the guest name about 300ms after the last keystroke", async () => {
    vi.useFakeTimers()
    const fetchMock = vi.fn(async (input: Request) => {
      // The stub stands in for the server: a request without the
      // guestName parameter returns the full list, a filtered one
      // returns only the matching guest.
      const url = new URL(input.url)
      if (url.searchParams.get("guestName") === null) {
        return jsonResponse(envelope({ bookings: [booking()] }))
      }
      return jsonResponse(
        envelope({
          bookings: [booking({ guestName: "Анна Смирнова", guestEmail: "anna@example.com" })],
        }),
      )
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
