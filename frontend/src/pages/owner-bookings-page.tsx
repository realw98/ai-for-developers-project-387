import { useCallback, useEffect, useRef, useState } from "react"
import { Link } from "react-router"

import { OwnerNav } from "@/components/owner-nav"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import type { OwnerBooking, OwnerMeetingType } from "@/generated/types.gen"
import { formatBookingDate } from "@/lib/booking-route-utils"
import { formatSlotTime } from "@/lib/plain-date"
import { listOwnerBookings } from "@/lib/api"
import { useDebouncedValue } from "@/lib/use-debounced-value"

const GUEST_NAME_DEBOUNCE_MS = 300
const ALL_TYPES_LABEL = "Все типы"

type LoadState = "loading" | "error" | "ready"

type AppliedFilters = {
  guestName: string
  meetingTypeId: number | null
}

const NO_FILTERS: AppliedFilters = { guestName: "", meetingTypeId: null }

export function OwnerBookingsPage() {
  const [guestName, setGuestName] = useState("")
  const debouncedGuestName = useDebouncedValue(guestName, GUEST_NAME_DEBOUNCE_MS)
  // The filters actually applied to requests — the single source of truth
  // for what the list is filtered by. The debounce effect keeps
  // guestName in sync with the typed input (trimmed, so whitespace-only
  // input is no name filter at all — the same rule the server applies
  // defensively), the select updates the type immediately, and the
  // reset action writes both at once so a single action reloads the
  // full list instead of waiting out the debounce with stale criteria.
  const [appliedFilters, setAppliedFilters] = useState<AppliedFilters>(NO_FILTERS)
  const [bookings, setBookings] = useState<OwnerBooking[]>([])
  const [meetingTypes, setMeetingTypes] = useState<OwnerMeetingType[]>([])
  const [loadState, setLoadState] = useState<LoadState>("loading")
  // Only the latest request may apply its result: a slower stale response
  // resolving after a newer one must never overwrite the fresher list.
  const latestRequestIdRef = useRef(0)

  useEffect(() => {
    const trimmed = debouncedGuestName.trim()
    setAppliedFilters((current) =>
      current.guestName === trimmed ? current : { ...current, guestName: trimmed },
    )
  }, [debouncedGuestName])

  const selectMeetingType = (value: number | null) => {
    setAppliedFilters((current) =>
      current.meetingTypeId === value ? current : { ...current, meetingTypeId: value },
    )
  }

  const loadBookings = useCallback(async (filters: AppliedFilters) => {
    const requestId = ++latestRequestIdRef.current
    setLoadState("loading")
    const query: { guestName?: string; meetingTypeId?: number } = {}
    if (filters.guestName !== "") {
      query.guestName = filters.guestName
    }
    if (filters.meetingTypeId !== null) {
      query.meetingTypeId = filters.meetingTypeId
    }
    const { data, response } =
      Object.keys(query).length > 0 ? await listOwnerBookings({ query }) : await listOwnerBookings()

    if (!response?.ok || data === undefined) {
      if (latestRequestIdRef.current === requestId) {
        setLoadState("error")
      }
      return
    }

    if (latestRequestIdRef.current !== requestId) {
      return
    }

    setBookings(data.bookings)
    setMeetingTypes(data.meetingTypes)
    setLoadState("ready")
  }, [])

  useEffect(() => {
    void loadBookings(appliedFilters)
  }, [loadBookings, appliedFilters])

  const filtersActive = appliedFilters.guestName !== "" || appliedFilters.meetingTypeId !== null

  const resetFilters = () => {
    setGuestName("")
    setAppliedFilters((current) => (current === NO_FILTERS ? current : NO_FILTERS))
  }

  return (
    <main className="min-h-screen w-full bg-[#f7f6f2] px-6 py-12 text-[#20251f] sm:px-10 lg:px-16">
      <div className="mx-auto w-full max-w-3xl">
        <Link
          className="text-sm font-medium text-[#666a62] transition-colors hover:text-[#30352e]"
          to="/"
        >
          <span aria-hidden="true">←</span> На главную
        </Link>

        <p className="mt-6 text-xs font-semibold tracking-[0.2em] text-[#687362] uppercase sm:text-sm">
          Администрирование
        </p>
        <OwnerNav active="/owner/bookings" />
        <h1 className="mt-6 text-4xl leading-tight font-semibold tracking-[-0.04em] sm:text-5xl">
          Предстоящие встречи
        </h1>
        <p className="mt-5 text-base leading-7 text-[#666a62]">
          Все забронированные встречи гостей — от ближайшей к дальней.
        </p>

        <div className="mt-6 flex flex-wrap items-end gap-3">
          <div className="min-w-0 flex-1 space-y-2">
            <Label htmlFor="guest-name-search">Поиск по имени гостя</Label>
            <Input
              id="guest-name-search"
              type="search"
              placeholder="Начните вводить имя"
              value={guestName}
              onChange={(event) => setGuestName(event.target.value)}
            />
          </div>

          <div className="space-y-2">
            <Label htmlFor="meeting-type-filter">Тип встречи</Label>
            <Select
              items={[
                { value: null, label: ALL_TYPES_LABEL },
                ...meetingTypes.map((type) => ({ value: type.id, label: type.name })),
              ]}
              value={appliedFilters.meetingTypeId}
              onValueChange={(value) => selectMeetingType(value as number | null)}
            >
              <SelectTrigger id="meeting-type-filter" className="w-44">
                <SelectValue placeholder={ALL_TYPES_LABEL} />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value={null}>{ALL_TYPES_LABEL}</SelectItem>
                {meetingTypes.map((type) => (
                  <SelectItem key={type.id} value={type.id}>
                    <span>{type.name}</span>
                    {type.status === "removed" && (
                      <span className="rounded-full border border-[#e7e5df] px-2.5 py-0.5 text-xs font-medium text-[#8a8f85]">
                        Тип удалён
                      </span>
                    )}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          {filtersActive && (
            <Button variant="outline" onClick={resetFilters}>
              Сбросить фильтры
            </Button>
          )}
        </div>

        {loadState === "loading" && <BookingsSkeleton />}

        {loadState === "error" && (
          <section className="mt-8 rounded-2xl border border-[#d6d8d1] bg-white p-8 text-center">
            <h2 className="text-lg font-semibold">Не удалось загрузить встречи</h2>
            <p className="mt-2 text-sm text-[#666a62]">Проверьте подключение и попробуйте снова.</p>
            <Button
              variant="outline"
              className="mt-5"
              onClick={() => {
                void loadBookings(appliedFilters)
              }}
            >
              Повторить
            </Button>
          </section>
        )}

        {loadState === "ready" && bookings.length === 0 && meetingTypes.length === 0 && (
          <EmptyState
            title="Нет предстоящих встреч"
            hint="Здесь появятся встречи, забронированные гостями."
          />
        )}

        {loadState === "ready" && bookings.length === 0 && meetingTypes.length > 0 && (
          <EmptyState
            title="Ничего не найдено"
            hint="По этим фильтрам предстоящих встреч нет. Сбросьте их, чтобы увидеть полный список."
          />
        )}

        {loadState === "ready" && bookings.length > 0 && <BookingsAgenda bookings={bookings} />}
      </div>
    </main>
  )
}

function EmptyState({ title, hint }: { title: string; hint: string }) {
  return (
    <section className="mt-8 rounded-2xl border border-[#d6d8d1] bg-white p-10 text-center">
      <h2 className="text-lg font-semibold">{title}</h2>
      <p className="mt-2 text-sm leading-6 text-[#666a62]">{hint}</p>
    </section>
  )
}

function BookingsAgenda({ bookings }: { bookings: OwnerBooking[] }) {
  const timeZone = bookings[0].timeZone
  // The API already sorts by start, so grouping consecutive dates keeps
  // the agenda in the server's chronological order.
  const days: { date: string; entries: OwnerBooking[] }[] = []
  for (const booking of bookings) {
    const date = booking.start.slice(0, 10)
    const lastDay = days.at(-1)
    if (lastDay !== undefined && lastDay.date === date) {
      lastDay.entries.push(booking)
    } else {
      days.push({ date, entries: [booking] })
    }
  }

  return (
    <div className="mt-8">
      <p className="text-sm text-[#8a8f85]">Время указано в часовом поясе {timeZone}</p>
      {days.map((day) => (
        <section key={day.date} aria-labelledby={`booking-day-${day.date}`} className="mt-8">
          <h2
            id={`booking-day-${day.date}`}
            className="text-sm font-semibold tracking-[0.15em] text-[#687362] uppercase"
          >
            {formatBookingDate(day.date)}
          </h2>
          <ul className="mt-4 space-y-4">
            {day.entries.map((booking) => (
              <BookingCard key={booking.id} booking={booking} />
            ))}
          </ul>
        </section>
      ))}
    </div>
  )
}

function BookingCard({ booking }: { booking: OwnerBooking }) {
  const timeLabel = `${formatSlotTime(booking.start)}–${formatSlotTime(booking.end)}`

  return (
    <li className="rounded-2xl border border-[#d6d8d1] bg-white p-6">
      <div className="flex flex-wrap items-center gap-3">
        <p className="font-semibold">{timeLabel}</p>
        <h3 className="text-lg font-semibold tracking-[-0.01em]">{booking.meetingTypeName}</h3>
        {booking.meetingTypeStatus === "removed" && (
          <span className="rounded-full border border-[#e7e5df] px-2.5 py-0.5 text-xs font-medium text-[#8a8f85]">
            Тип удалён
          </span>
        )}
      </div>
      <p className="mt-2 text-sm text-[#666a62]">
        {booking.guestName} · {booking.guestEmail}
      </p>
    </li>
  )
}

function BookingsSkeleton() {
  return (
    <div role="status" aria-busy="true" className="mt-8 space-y-4">
      <span className="sr-only">Загружаем предстоящие встречи…</span>
      {[0, 1, 2].map((row) => (
        <div
          key={row}
          className="h-20 animate-pulse rounded-2xl border border-[#e7e5df] bg-white"
        />
      ))}
    </div>
  )
}
