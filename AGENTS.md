# Инструкции для агентов

## Project Overview

Календарь бронирования звонков. Общее описание функциональности находится в `README.md`

## Структура проекта и стек

- Frontend находится в `frontend/` (Typescript 7.0/Vite/React), backend — в `backend/` (Python/Flask/SQLAlchemy); фабрика приложения — `backend/app:create_app`.
- Во frontend используются компоненты shadecn/ui, которые установлены в `frontend/src/components/ui/`, при необходиомсти предлагай доустановить нужные компоненты, вместо того чтобы создавать их с нуля
- Контракт API описан в TypeSpec в `spec/`; из него генерируется `spec/openapi.yaml`. Frontend SDK генерируется из OpenAPI в `frontend/src/generated/` с настройками из `frontend/openapi-ts.config.ts`. Backend-модели генерируются из той же OpenAPI-спецификации в `backend/app/generated/models.py`.

## Команды и ограничения

- Используй `make install` для установки закреплённых инструментов и зависимостей. 
- `make dev` запускает оба сервера в режиме разработчика; Vite проксирует `/api` на Flask (`127.0.0.1:5000`).
- В production режиме Flask проксирует собранный frontend. 
- И в production и в development режиме у API и фронтенда одинаковый origin, поэтому заботиться о CORS не нужно.
- После изменения TypeSpec-контракта пересобери OpenAPI и оба SDK по порядку: `make build-openapi`, затем `make build-frontend-sdk` и `make build-backend-sdk`. `make build` выполняет генерацию OpenAPI и обоих SDK, а затем сборку frontend.
- CI в `.github/workflows/quality-gates.yml` дополнительно запускает Playwright E2E (для PR — на точном head SHA с отчетом и trace в Actions artifacts; для push и manual dispatch — в общем quality-gates job). Локально: `make test-e2e`; не входит в `make check`. После `make check` CI сверяет Git diff артефактов: устаревшие `spec/openapi.yaml`, `frontend/src/generated/` или `backend/app/generated/models.py` провалят CI. Коммить актуальные артефакты, обновлённые через `make build`.
- Перед завершением запускай `make check`: он выполняет lint, проверку форматирования frontend, тесты, frontend build и проверки Dockerfile, инструкций, зависимостей и секретов. Для отдельных проверок есть `make lint-frontend`, `make check-format-frontend`, `make format-frontend`, `make lint-backend`, `make test-frontend`, `make test-backend`.
- Для форматирования frontend используй Oxfmt: `make format-frontend` применяет форматирование, а `make check-format-frontend` проверяет его без изменения файлов. Каталоги `frontend/src/generated/` и `frontend/src/components/ui/` исключены.
- Для одного теста: `cd frontend && pnpm test -- src/pages/home-page.test.tsx` или `cd backend && uv run pytest tests/test_health.py::test_health`.
- `frontend/dist/` — генерируемая сборка: меняй исходники в `frontend/src/`, не сборочные файлы. Backend отдаёт эту сборку.
- Файлы `frontend/src/generated/` — результат генерации SDK; обновляй их через `make build-frontend-sdk`, не редактируй вручную.
- `backend/app/generated/models.py` — сгенерированные Pydantic-модели; обновляй их через `make build-backend-sdk`, не редактируй вручную.
- Docker при старте применяет миграции через Alembic перед запуском Gunicorn.
- Не отключай lint- и security-проверки ради прохождения CI; исключения должны быть узкими и согласованными с человеком.
- `.github/workflows/hexlet-check.yml` автоматически используется проверками Хекслета — не удаляй и не редактируй его.
- Правила оформления коммитов смотри в `docs/agents/git-workflow.md`
- You are operating in an environment where `ast-grep` is installed. For any code search that requires understanding of syntax or code structure, prefer using `ast-grep --lang [language] -p '<pattern>'`. Adjust the `--lang` flag for the specific programming language. 


## Agent skills

### Issue tracker

Issues and specs live in this repo's GitHub Issues; use the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Use the standard labels `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, and `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: root `GLOSSARY.md` and `docs/adr/`. See `docs/agents/domain.md`.

### Commits and Pull requests

See `docs/agents/git-workflow.md`
