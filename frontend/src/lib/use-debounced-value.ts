import { useEffect, useState } from "react"

/**
 * Returns `value` updated only after it has stayed unchanged for
 * `delayMs`. Effects that depend on the returned value re-run once per
 * burst of changes instead of on every keystroke.
 */
export function useDebouncedValue<T>(value: T, delayMs: number): T {
  const [debouncedValue, setDebouncedValue] = useState(value)

  useEffect(() => {
    const timer = setTimeout(() => setDebouncedValue(value), delayMs)
    return () => clearTimeout(timer)
  }, [value, delayMs])

  return debouncedValue
}
