import { useEffect, useRef } from "react"
import { Link, useLocation, useNavigate } from "react-router"

import { toast } from "@/components/ui/toast"

const BOOKING_SUCCESS_TITLE = "Встреча забронирована"
const BOOKING_TOAST_TIMEOUT_MS = 5000

export function HomePage() {
  const location = useLocation()
  const navigate = useNavigate()
  const bookingToastShown = useRef(false)

  useEffect(() => {
    const state = location.state as { bookingSuccess?: boolean } | null
    if (state?.bookingSuccess !== true || bookingToastShown.current) {
      return
    }

    bookingToastShown.current = true
    toast.add({
      title: BOOKING_SUCCESS_TITLE,
      type: "success",
      timeout: BOOKING_TOAST_TIMEOUT_MS,
    })
    // Drop the one-shot navigation state so a refresh does not toast again.
    navigate(location.pathname, { replace: true, state: null })
  }, [location, navigate])

  return (
    <main className="relative flex min-h-screen w-full flex-col overflow-hidden bg-[#f7f6f2] text-left text-[#20251f]">
      <div aria-hidden="true" className="pointer-events-none absolute inset-0 overflow-hidden">
        <div className="absolute -right-52 -top-56 size-[38rem] rounded-full border border-[#e7e5df] sm:-right-32" />
        <div className="absolute -right-24 top-28 size-72 rounded-full border border-[#ebe9e3] sm:right-20 sm:top-40" />
      </div>

      <header className="relative mx-auto flex w-full max-w-7xl items-center justify-between px-6 py-7 sm:px-10 lg:px-16">
        <p className="flex items-center gap-3 text-sm font-medium tracking-wide text-[#4c5149]">
          <span aria-hidden="true" className="size-2 rounded-full bg-[#63705d]" />
          Календарь встреч
        </p>
        <Link
          className="inline-flex min-h-10 items-center rounded-full border border-[#d6d8d1] px-5 py-2 text-sm font-medium text-[#30352e] transition-colors hover:bg-white focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-[#252a23]"
          to="/owner/meeting-types"
        >
          Вход для владельца
        </Link>
      </header>

      <section className="relative mx-auto flex w-full max-w-7xl flex-1 items-center px-6 pb-24 pt-16 sm:px-10 sm:pb-32 lg:px-16">
        <div className="max-w-4xl">
          <p className="text-xs font-semibold tracking-[0.2em] text-[#687362] uppercase sm:text-sm">
            Планирование встреч
          </p>
          <h1 className="mt-6 max-w-4xl text-5xl leading-[1.04] font-semibold tracking-[-0.05em] text-[#20251f] sm:text-6xl lg:text-7xl">
            Договориться о встрече — просто
          </h1>
          <p className="mt-7 max-w-xl text-lg leading-8 text-[#666a62] sm:text-xl">
            Сервис помогает выбрать подходящий формат встречи и удобное время в календаре.
          </p>
          <Link
            className="mt-10 inline-flex min-h-12 items-center gap-4 rounded-full bg-[#252a23] px-7 py-3 text-base font-medium text-white transition-colors hover:bg-[#3a4137] focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-[#252a23]"
            to="/booking"
          >
            Записаться
            <span aria-hidden="true" className="text-lg leading-none">
              →
            </span>
          </Link>
        </div>
      </section>
    </main>
  )
}
