import { afterEach, beforeAll, describe, expect, it, vi } from "vitest"
import { render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router"

import { client } from "@/generated/client.gen"
import type { OwnerMeetingType } from "@/generated/types.gen"
import { AppRouter } from "@/app/router"
import { OwnerMeetingTypesPage } from "@/pages/owner-meeting-types-page"
import { Toaster } from "@/components/ui/toast"

const jsonResponse = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  })

const activeType = (overrides: Partial<OwnerMeetingType> = {}): OwnerMeetingType => ({
  id: 1,
  name: "Знакомственный звонок",
  description: "Первая встреча для знакомства",
  durationMinutes: 30,
  status: "active",
  ...overrides,
})

type RequestHandler = (options: {
  url: string
  method: string
  body: unknown
}) => Response | Promise<Response>

function stubFetch(handler: RequestHandler) {
  const fetchMock = vi.fn(async (input: Request) => {
    const method = input.method
    const body =
      method === "POST" || method === "PUT" || method === "PATCH"
        ? await input.clone().json()
        : undefined

    return handler({ url: input.url, method, body })
  })

  vi.stubGlobal("fetch", fetchMock)

  return fetchMock
}

function renderPage() {
  return render(
    <Toaster>
      <MemoryRouter>
        <OwnerMeetingTypesPage />
      </MemoryRouter>
    </Toaster>,
  )
}

describe("owner meeting types page", () => {
  beforeAll(() => {
    client.setConfig({ baseUrl: "http://localhost/api" })
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it("navigates from the home page to the owner meeting types page", async () => {
    const user = userEvent.setup()
    stubFetch(({ url }) => {
      if (url.endsWith("/api/owner/meeting-types")) {
        return jsonResponse([])
      }
      throw new Error(`Unexpected request: ${url}`)
    })
    render(
      <Toaster>
        <AppRouter />
      </Toaster>,
    )

    await user.click(screen.getByRole("link", { name: "Вход для владельца" }))

    expect(screen.getByRole("heading", { level: 1, name: "Типы встреч" })).toBeInTheDocument()
  })

  it("shows active and removed types in separate sections", async () => {
    stubFetch(({ url }) => {
      if (url.endsWith("/api/owner/meeting-types")) {
        return jsonResponse([
          activeType({ id: 3, name: "Консультация", durationMinutes: 60 }),
          activeType({ id: 2, name: "Разбор кода" }),
          activeType({
            id: 1,
            name: "Старый формат",
            status: "removed",
          }),
        ])
      }
      throw new Error(`Unexpected request: ${url}`)
    })
    renderPage()

    expect(await screen.findByText("Консультация")).toBeInTheDocument()
    expect(screen.getByText("Разбор кода")).toBeInTheDocument()
    expect(screen.getByText("Старый формат")).toBeInTheDocument()
    expect(screen.getByText("Удалённые")).toBeInTheDocument()
  })

  it("shows an empty state with a call to action", async () => {
    stubFetch(({ url }) => {
      if (url.endsWith("/api/owner/meeting-types")) {
        return jsonResponse([])
      }
      throw new Error(`Unexpected request: ${url}`)
    })
    renderPage()

    expect(await screen.findByText("Активных типов встреч нет")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Создать тип встречи" })).toBeInTheDocument()
  })

  it("shows a load error and retries on demand", async () => {
    const user = userEvent.setup()
    let failures = 1
    stubFetch(({ url }) => {
      if (!url.endsWith("/api/owner/meeting-types")) {
        throw new Error(`Unexpected request: ${url}`)
      }
      if (failures > 0) {
        failures -= 1
        return new Response("boom", { status: 500 })
      }
      return jsonResponse([activeType()])
    })
    renderPage()

    expect(await screen.findByText("Не удалось загрузить типы встреч")).toBeInTheDocument()

    await user.click(screen.getByRole("button", { name: "Повторить" }))

    expect(await screen.findByText("Знакомственный звонок")).toBeInTheDocument()
  })

  it("creates a meeting type and shows it in the list", async () => {
    const user = userEvent.setup()
    let meetingTypes: OwnerMeetingType[] = [activeType({ id: 1, name: "Разбор кода" })]
    let postedBody: unknown
    stubFetch(({ url, method, body }) => {
      if (url.endsWith("/api/owner/meeting-types") && method === "GET") {
        return jsonResponse(meetingTypes)
      }
      if (url.endsWith("/api/owner/meeting-types") && method === "POST") {
        postedBody = body
        const created = activeType({ id: 2, ...(body as object) })
        meetingTypes = [created, ...meetingTypes]
        return jsonResponse(created, 201)
      }
      throw new Error(`Unexpected request: ${method} ${url}`)
    })
    renderPage()

    expect(await screen.findByText("Разбор кода")).toBeInTheDocument()

    await user.click(screen.getByRole("button", { name: "Новый тип встречи" }))

    await user.type(screen.getByLabelText("Название"), "  Знакомство  ")
    await user.type(screen.getByLabelText("Описание"), "  Первая встреча  ")
    await user.click(screen.getByRole("button", { name: "Создать" }))

    expect(await screen.findByText("Знакомство")).toBeInTheDocument()
    expect(await screen.findByText("Тип встречи создан")).toBeInTheDocument()
    expect(screen.queryByRole("form", { name: "Новый тип встречи" })).not.toBeInTheDocument()

    await waitFor(() => expect(postedBody).toBeDefined())
    expect(postedBody).toEqual({
      name: "Знакомство",
      description: "Первая встреча",
      durationMinutes: 30,
    })
  })

  it("shows field errors without losing input when validation fails", async () => {
    const user = userEvent.setup()
    const fetchMock = stubFetch(({ url }) => {
      if (url.endsWith("/api/owner/meeting-types")) {
        return jsonResponse([])
      }
      throw new Error(`Unexpected request: ${url}`)
    })
    renderPage()

    await user.click(await screen.findByRole("button", { name: "Новый тип встречи" }))
    await user.type(screen.getByLabelText("Название"), "  ")
    await user.click(screen.getByRole("button", { name: "Создать" }))

    expect(screen.getByText("Введите название (1–120 символов).")).toBeInTheDocument()
    expect(screen.getByText("Введите описание (1–2000 символов).")).toBeInTheDocument()

    await user.type(screen.getByLabelText("Название"), "Звонок")
    await user.click(screen.getByRole("button", { name: "Создать" }))

    expect(screen.queryByText("Введите название (1–120 символов).")).not.toBeInTheDocument()
    expect(screen.getByLabelText("Название")).toHaveValue("  Звонок")
    expect(fetchMock).not.toHaveBeenCalledWith(expect.objectContaining({ method: "POST" }))
  })

  it("shows a duplicate name error from the server without losing input", async () => {
    const user = userEvent.setup()
    stubFetch(({ url, method }) => {
      if (url.endsWith("/api/owner/meeting-types") && method === "GET") {
        return jsonResponse([])
      }
      if (url.endsWith("/api/owner/meeting-types") && method === "POST") {
        return jsonResponse(
          {
            code: "DUPLICATE_MEETING_TYPE_NAME",
            message: "Активный тип встречи с таким названием уже существует.",
          },
          409,
        )
      }
      throw new Error(`Unexpected request: ${method} ${url}`)
    })
    renderPage()

    await user.click(await screen.findByRole("button", { name: "Новый тип встречи" }))
    await user.type(screen.getByLabelText("Название"), "Звонок")
    await user.type(screen.getByLabelText("Описание"), "Короткий звонок")
    await user.click(screen.getByRole("button", { name: "Создать" }))

    expect(
      await screen.findByText("Активный тип встречи с таким названием уже существует."),
    ).toBeInTheDocument()
    expect(screen.getByLabelText("Название")).toHaveValue("Звонок")
    expect(screen.getByLabelText("Описание")).toHaveValue("Короткий звонок")
    expect(screen.getByRole("form", { name: "Новый тип встречи" })).toBeInTheDocument()
  })

  it("shows server field errors without losing input", async () => {
    const user = userEvent.setup()
    stubFetch(({ url, method }) => {
      if (url.endsWith("/api/owner/meeting-types") && method === "GET") {
        return jsonResponse([])
      }
      if (url.endsWith("/api/owner/meeting-types") && method === "POST") {
        return jsonResponse(
          {
            code: "VALIDATION_ERROR",
            message: "Проверьте корректность заполнения полей.",
            fieldErrors: [
              {
                field: "name",
                message: "Название должно быть строкой от 1 до 120 символов.",
              },
            ],
          },
          400,
        )
      }
      throw new Error(`Unexpected request: ${method} ${url}`)
    })
    renderPage()

    await user.click(await screen.findByRole("button", { name: "Новый тип встречи" }))
    await user.type(screen.getByLabelText("Название"), "Звонок")
    await user.type(screen.getByLabelText("Описание"), "Короткий звонок")
    await user.click(screen.getByRole("button", { name: "Создать" }))

    expect(
      await screen.findByText("Название должно быть строкой от 1 до 120 символов."),
    ).toBeInTheDocument()
    expect(screen.getByLabelText("Название")).toHaveValue("Звонок")
  })

  it("removes a meeting type after confirmation and moves it to removed", async () => {
    const user = userEvent.setup()
    let meetingTypes: OwnerMeetingType[] = [activeType()]
    stubFetch(({ url, method }) => {
      if (url.endsWith("/api/owner/meeting-types") && method === "GET") {
        return jsonResponse(meetingTypes)
      }
      if (url.endsWith(`/api/owner/meeting-types/${meetingTypes[0].id}`) && method === "DELETE") {
        meetingTypes = meetingTypes.map((meetingType) => ({
          ...meetingType,
          status: "removed" as const,
        }))
        return new Response(null, { status: 204 })
      }
      throw new Error(`Unexpected request: ${method} ${url}`)
    })
    renderPage()

    await user.click(await screen.findByRole("button", { name: "Удалить" }))

    expect(screen.getByText("Удалить тип встречи «Знакомственный звонок»?")).toBeInTheDocument()
    expect(
      screen.getByText(
        "Тип исчезнет из каталога гостей, и восстановить его будет нельзя. Уже забронированные встречи останутся в расписании.",
      ),
    ).toBeInTheDocument()

    await user.click(screen.getByRole("button", { name: "Удалить безвозвратно" }))

    expect(await screen.findByText("Тип встречи удалён")).toBeInTheDocument()
    expect(screen.getByText("Удалённые")).toBeInTheDocument()
    expect(screen.getByText("Удалён")).toBeInTheDocument()
  })

  it("cancelling the confirmation keeps the type active", async () => {
    const user = userEvent.setup()
    const fetchMock = stubFetch(({ url }) => {
      if (url.endsWith("/api/owner/meeting-types")) {
        return jsonResponse([activeType()])
      }
      throw new Error(`Unexpected request: ${url}`)
    })
    renderPage()

    await user.click(await screen.findByRole("button", { name: "Удалить" }))
    await user.click(screen.getByRole("button", { name: "Отмена" }))

    expect(screen.queryByText("Тип встречи удалён")).not.toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(screen.getByRole("button", { name: "Удалить" })).toBeInTheDocument()
  })

  it("keeps the type active when removal fails and allows a retry", async () => {
    const user = userEvent.setup()
    let failures = 1
    stubFetch(({ url, method }) => {
      if (url.endsWith("/api/owner/meeting-types") && method === "GET") {
        return jsonResponse([activeType()])
      }
      if (method === "DELETE") {
        if (failures > 0) {
          failures -= 1
          return new Response("boom", { status: 500 })
        }
        return new Response(null, { status: 204 })
      }
      throw new Error(`Unexpected request: ${method} ${url}`)
    })
    renderPage()

    await user.click(await screen.findByRole("button", { name: "Удалить" }))
    await user.click(screen.getByRole("button", { name: "Удалить безвозвратно" }))

    expect(await screen.findByText("Не удалось удалить тип встречи")).toBeInTheDocument()

    // The confirmation stays open, so the owner can retry immediately.
    await user.click(screen.getByRole("button", { name: "Удалить безвозвратно" }))

    expect(await screen.findByText("Тип встречи удалён")).toBeInTheDocument()
  })

  it("reports a type that was already removed elsewhere", async () => {
    const user = userEvent.setup()
    let meetingTypes: OwnerMeetingType[] = [activeType()]
    stubFetch(({ url, method }) => {
      if (url.endsWith("/api/owner/meeting-types") && method === "GET") {
        return jsonResponse(meetingTypes)
      }
      if (url.endsWith("/api/owner/meeting-types/1") && method === "DELETE") {
        meetingTypes = []
        return jsonResponse(
          { code: "MEETING_TYPE_NOT_FOUND", message: "Тип встречи не найден или удалён." },
          404,
        )
      }
      throw new Error(`Unexpected request: ${method} ${url}`)
    })
    renderPage()

    await user.click(await screen.findByRole("button", { name: "Удалить" }))
    await user.click(screen.getByRole("button", { name: "Удалить безвозвратно" }))

    expect(await screen.findByText("Тип встречи уже удалён")).toBeInTheDocument()
  })
})
