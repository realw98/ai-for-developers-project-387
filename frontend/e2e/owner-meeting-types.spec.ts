import { expect, test } from "@playwright/test"

test("the owner creates a meeting type and sees it in the list", async ({ page }) => {
  const name = `Знакомство ${Date.now()}`

  await page.goto("/")

  await page.getByRole("link", { name: "Вход для владельца" }).click()

  await expect(page.getByRole("heading", { level: 1, name: "Типы встреч" })).toBeVisible()

  await page.getByRole("button", { name: "Новый тип встречи" }).click()

  await page.getByLabel("Название").fill("   ")
  await page.getByRole("button", { name: "Создать", exact: true }).click()

  await expect(page.getByText("Введите название (1–120 символов).")).toBeVisible()
  await expect(page.getByText("Введите описание (1–2000 символов).")).toBeVisible()

  await page.getByLabel("Название").fill(name)
  await page.getByLabel("Описание").fill("Первая встреча для знакомства")

  await page.getByLabel("Длительность").click()
  await page.getByRole("option", { name: "45 минут" }).click()

  await page.getByRole("button", { name: "Создать", exact: true }).click()

  await expect(page.getByText("Тип встречи создан")).toBeVisible()
  await expect(page.getByRole("heading", { level: 3, name })).toBeVisible()
  await expect(page.getByText("45 минут")).toBeVisible()

  await page.getByRole("button", { name: "Новый тип встречи" }).click()

  await page.getByLabel("Название").fill(name)
  await page.getByLabel("Описание").fill("Дубль названия")
  await page.getByRole("button", { name: "Создать", exact: true }).click()

  await expect(
    page.getByText("Активный тип встречи с таким названием уже существует."),
  ).toBeVisible()
  await expect(page.getByLabel("Название")).toHaveValue(name)
})
