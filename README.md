# Календарь звонков


[![hexlet-check](https://github.com/realw98/ai-for-developers-project-386/actions/workflows/hexlet-check.yml/badge.svg)](https://github.com/realw98/ai-for-developers-project-386/actions)

[Демо-приложение](https://realw98-calendar-app.onrender.com)

## Как это должно работать.

Cервис-календарь, где владелец публикует типы встреч, а другой человек выбирает свободное время и бронирует встречу.

В проекте есть две условные роли: владелец календаря и гости. Регистрации и авторизации нет. Владелец календаря это один заранее заданный профиль, который по умолчанию используется в админской части. Гость бронирует слоты без создания аккаунта и без входа в систему.

Более детальный сценарий: `docs/scenario.md`


## Стек

Frontend: Typescript, React, Vite, vitest, shadecn/ui.
Backend: Python, flask, SQLAlchemy + Alembic, SQLite.
API спецификация: TypeSpec

Приложение делается в подходе Design First: сначала фиксируем поведение системы и API-контракт, потом реализуем фронтенд и бекенд по нему раздельно. Контракт задаёт границу между частями приложения и остаётся единым источником правды.

## Установка

```bash
git clone https://github.com/realw98/ai-for-developers-project-386.git

cd ai-for-developers-project-386

make install
```

This installs the pinned project tools, dependencies, and local Git hooks.

## Использование

### Development
Эта команда запустит серверы для фронтенда и бэкенда параллельно
```bash
make dev
```

Или через mise и Pitchfork:

```bash
mise run dev
```
ИЛИ
можно запустить серверы раздельно в разных терминалах
```bash
make dev-backend

make dev-frontend
```

### Деплой на Render

Конфигурация Render находится в корневом файле `render.yaml`. 

- Первый деплой запускается при создании сервиса. В дальнейшем автодеплой отключён.

Для ручного деплоя последнего коммита:

1. Откройте сервис в Render Dashboard.
2. Перейдите на вкладку **Deploys**.
3. Выберите **Manual Deploy → Deploy latest commit**.

Сервис использует бесплатный тариф. SQLite хранится на эфемерной файловой системе: данные могут пропасть при деплое, перезапуске или остановке сервиса после простоя. Бесплатный сервис останавливается после 15 минут без запросов; первый запрос после остановки может запускаться около минуты. Порт приложения берётся из переменной `PORT`.

### Render MCP для OpenCode

В `opencode.json` настроен hosted Render MCP. Перед запуском OpenCode задайте API-ключ Render в окружении, не добавляя его в репозиторий:

```bash
export RENDER_API_KEY="your-render-api-key"
opencode
```

Создайте API-ключ в Render Dashboard с нужными правами для вашего workspace. MCP может выполнять операции управления Render, включая запуск деплоев и изменение переменных окружения.

### OpenCode в GitHub Actions

Комментарии начинающиеся `/opencode` и `/oc` запускают owner-authorized workflow для triage, реализации и review. Инструкции, режимы, права и настройка `OPENCODE_API_KEY` описаны в [OpenCode GitHub Actions](docs/agents/opencode-github-actions.md).

Использование (если режим не задан, то по умолчанию используется ask). Команды `triage`, `implement` и `implement-spec` запускаются и без аргументов на текущем issue; `/oc review` без аргументов использует diff текущего PR. Дополнительный текст задаёт фокус, а не заменяет контекст. Triage доступен только на issue и сразу применяет метки. Исключение — `/oc review` в обычном issue: без текста он показывает справку, потому что нет diff для сравнения; нужен запрос с fixed point.

| Режим | Поведение |
| --- | --- |
| `/oc ask <request>` | Агент работает в read-only с минимальными правами |
| `/oc triage [request]` | Триаж текущего issue: сразу применяет метки категории и состояния |
| `/oc implement [request]` | Имплементация текущего issue в отдельной ветке и создание PR |
| `/oc implement-spec [request]` | Имплементация spec/tickets и добавляет closing references на них в PR |
| `/oc review [request]` | two-axis code review, read-only; в комментарии к PR — ревью diff относительно целевой ветки, в обычном issue нужен fixed point в запросе |
| `/oc full <request>` | Произвольный запрос, агент работает с полными owner-authorized правами |

### Тесты

```bash
make test          # unit-тесты frontend и backend
```

Playwright E2E (Chromium) поднимает backend с изолированной временной SQLite-БД и dev-сервер frontend:

```bash
make test-e2e
```

Перед первым запуском один раз установи браузер: `make install-e2e`.

E2E не входит в локальный `make check`. Если на портах 5000/5173 уже работают dev-серверы, они будут переиспользованы без изоляции БД.

### CI

Воркфлоу [quality-gates](.github/workflows/quality-gates.yml) запускается на каждый push, pull request и ручной dispatch:

1. `make check` — те же проверки, что и локально, включая линтинг GitHub Actions workflows через jactionlint. Защищённый внешний workflow `hexlet-check.yml` исключён из этой проверки.
2. Проверка актуальности генерируемых файлов: после генерации в `make check` сравнивается Git diff для `spec/openapi.yaml`, `frontend/src/generated/` и `backend/app/generated/models.py`. Если любой из них изменился, CI завершается ошибкой и показывает diff — обновите артефакты локально через `make build` и закоммитьте их.
3. E2E-тесты: для PR отдельный job проверяет точный head SHA, не merge ref, и сохраняет HTML-отчёт и Playwright traces как Actions artifacts на 14 дней. Для push и ручного dispatch сохраняется запуск `make test-e2e` в общем quality-gates job.

Отдельный [auto-review](.github/workflows/auto-review.yml) workflow ревьюит внутренние PR при открытии, обновлении и переводе из draft. Fork PR проходят E2E, но не вызывают модельный review. Внутренние PR запускают `pull_request` workflow с `OPENCODE_API_KEY`; это осознанный риск: изменённый в PR workflow может получить секрет. В штатном пути reviewer использует скрипты, конфигурацию и `REVIEW.md` из default branch и не запускает код PR.

### Релизы

Релизами управляет [release-please](https://github.com/googleapis/release-please) (`.github/workflows/release-please.yml`). Коммиты следуют [Conventional Commits](docs/agents/git-workflow.md): `feat:` поднимает минорную версию, `fix:` — патченную. При каждом пуше в `main` release-please открывает release PR с обновлением `version.txt` и `CHANGELOG.md`. После merge такого PR автоматически создаётся tag `vX.Y.Z` и GitHub Release. Текущая версия приложения хранится в `version.txt`.

---

<details>
<summary>Автоматические тесты Хекслета</summary>

Тесты запускаются на каждый коммит. За запуск отвечает файл `.github/workflows/hexlet-check.yml` — не удаляйте и не переименовывайте ни его, ни репозиторий.

</details>
