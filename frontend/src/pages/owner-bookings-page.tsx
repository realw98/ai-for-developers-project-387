import { useCallback, useEffect, useState } from "react"
import { Link } from "react-router"

import { OwnerNav } from "@/components/owner-nav"
import { Button } from "@/components/ui/button"
import type { OwnerBooking, OwnerBookingMeetingType } from "@/generated/types.gen"
import { formatBookingDate } from "@/lib/booking-route-utils"
import { formatSlotTime } from "@/lib/plain-date"
import { listOwnerBookings } from "@/lib/api"

type LoadState = "loading" | "error" | "ready"

export function OwnerBookingsPage() {
  const [bookings, setBookings] = useState<OwnerBooking[]>([])
  const [meetingTypes, setMeetingTypes] = useState<OwnerBookingMeetingType[]>([])
  const [guestName, setGuestName] = useState("")
  const [debouncedGuestName, setDebouncedGuestName] = useState("")
  const [meetingTypeId, setMeetingTypeId] = useState("")
  const [loadState, setLoadState] = useState<LoadState>("loading")
  const [retryCount, setRetryCount] = useState(0)

  const loadBookings = useCallback(async (name: string, typeId: string) => {
    const { data, response } = await listOwnerBookings({
      query: {
        ...(name ? { guestName: name } : {}),
        ...(typeId ? { meetingTypeId: Number(typeId) } : {}),
      },
    })

    if (!response?.ok || data === undefined) {
      return undefined
    }

    return data
  }, [])

  useEffect(() => {
    const trimmedGuestName = guestName.trim()
    if (trimmedGuestName === debouncedGuestName) {
      return
    }

    const timeout = window.setTimeout(() => {
      setLoadState("loading")
      setDebouncedGuestName(trimmedGuestName)
    }, 300)
    return () => window.clearTimeout(timeout)
  }, [debouncedGuestName, guestName])

  useEffect(() => {
    let active = true
    void loadBookings(debouncedGuestName, meetingTypeId).then((data) => {
      if (active) {
        if (data === undefined) {
          setLoadState("error")
          return
        }
        setBookings(data.bookings)
        setMeetingTypes(data.meetingTypes)
        setLoadState("ready")
      }
    })
    return () => {
      active = false
    }
  }, [debouncedGuestName, loadBookings, meetingTypeId, retryCount])

  const filtersActive = guestName.trim() !== "" || meetingTypeId !== ""
  const clearFilters = () => {
    setLoadState("loading")
    setGuestName("")
    setDebouncedGuestName("")
    setMeetingTypeId("")
    setRetryCount((count) => count + 1)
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

        {meetingTypes.length > 0 && (
          <section aria-label="Фильтры встреч" className="mt-8 grid gap-4 sm:grid-cols-2">
            <label className="grid gap-2 text-sm font-medium">
              Имя гостя
              <input
                className="h-10 rounded-md border border-[#d6d8d1] bg-white px-3 font-normal"
                type="search"
                value={guestName}
                onChange={(event) => {
                  setGuestName(event.target.value)
                }}
              />
            </label>
            <label className="grid gap-2 text-sm font-medium">
              Тип встречи
              <select
                className="h-10 rounded-md border border-[#d6d8d1] bg-white px-3 font-normal"
                value={meetingTypeId}
                onChange={(event) => {
                  setLoadState("loading")
                  setMeetingTypeId(event.target.value)
                }}
              >
                <option value="">Все типы встреч</option>
                {meetingTypes.map((meetingType) => (
                  <option key={meetingType.id} value={meetingType.id}>
                    {meetingType.name}
                    {meetingType.status === "removed" ? " (тип удалён)" : ""}
                  </option>
                ))}
              </select>
            </label>
            {filtersActive && (
              <div className="sm:col-span-2">
                <Button variant="outline" onClick={clearFilters}>
                  Очистить фильтры
                </Button>
              </div>
            )}
          </section>
        )}

        {loadState === "loading" && <BookingsSkeleton />}

        {loadState === "error" && (
          <section className="mt-8 rounded-2xl border border-[#d6d8d1] bg-white p-8 text-center">
            <h2 className="text-lg font-semibold">Не удалось загрузить встречи</h2>
            <p className="mt-2 text-sm text-[#666a62]">Проверьте подключение и попробуйте снова.</p>
            <Button
              variant="outline"
              className="mt-5"
              onClick={() => {
                setLoadState("loading")
                setRetryCount((count) => count + 1)
              }}
            >
              Повторить
            </Button>
          </section>
        )}

        {loadState === "ready" && meetingTypes.length === 0 && (
          <section className="mt-8 rounded-2xl border border-[#d6d8d1] bg-white p-10 text-center">
            <h2 className="text-lg font-semibold">Нет предстоящих встреч</h2>
            <p className="mt-2 text-sm leading-6 text-[#666a62]">
              Здесь появятся встречи, забронированные гостями.
            </p>
          </section>
        )}

        {loadState === "ready" && meetingTypes.length > 0 && bookings.length === 0 && (
          <section className="mt-8 rounded-2xl border border-[#d6d8d1] bg-white p-10 text-center">
            <h2 className="text-lg font-semibold">Нет встреч по заданным фильтрам</h2>
            <p className="mt-2 text-sm leading-6 text-[#666a62]">
              Измените условия поиска или очистите фильтры.
            </p>
          </section>
        )}

        {loadState === "ready" && bookings.length > 0 && <BookingsAgenda bookings={bookings} />}
      </div>
    </main>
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
