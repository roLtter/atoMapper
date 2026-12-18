# atoMapper

Готовит пары XYZ для расчётов NEB в ORCA. Сервис сопоставляет атомы, совмещает структуры, показывает изменения связей и экспортирует итоговые XYZ.

## Быстрый старт

```powershell
docker compose up --build
```

Откройте интерфейс по адресу `http://localhost:3000`. Для облачного режима понадобится личный API-ключ Polza. Ручной режим не требует ключа.

## Режимы

### 1. Облако (polza.ai)

Загрузите два исходных XYZ и введите личный API-ключ Polza. Ключ передаётся с запросом и не сохраняется в файлах задачи. Общий ключ из `.env` не используется.

### 2. Ручной

1. На этапе **Подготовка** загрузите исходную пару XYZ. Скачайте `reactant_norm.xyz`, `product_norm.xyz` и `prompt.txt`.
2. Отправьте эти файлы в чат GPT. Промпт требует ответ из трёх вложений без сопроводительного текста: `mapping.json`, `reactant_mapped.xyz` и `product_mapped.xyz`. Реагент должен быть копией `reactant_norm.xyz`. В продукте GPT переставляет строки `product_norm.xyz` по `mapping.json` с сохранением координат.
3. На этапе **Импорт ответа** загрузите все три файла из GPT и нажмите **Построить отчёт и 3D**.

## Результат

Оба режима используют общий обработчик. Он проверяет перестановку и элементы, сравнивает варианты с учётом симметрии и связности, затем совмещает структуры по Кэбшу. В отчёте можно сравнить исходное и выбранное соответствия, посмотреть RMSD, изменения связей и предупреждения. Список вариантов отсортирован в порядке предпочтения и позволяет пересчитать результат с другим соответствием.

В 3D доступны исходные координаты, наложение продукта и раздельное управление камерами. Для дальнейшего расчёта скачайте `reactant_mapped.xyz` и `product_mapped.xyz` из atoMapper. Метрики и перестановка доступны в `mapping.json` и `report.md`.


## Архитектура

```
frontend (React + Tailwind + Vite)
    │  /api/*
    ▼
backend (Go / Gin)  ──jobs──►  chem-worker (FastAPI / RDKit)
                                   │
                                   ├─ /map          polza.ai mapping
                                   ├─ /normalize    manual prep
                                   └─ /from-mapping import mapped files
```


| Часть | Стек |
|-------|------|
| `frontend/` | React, TypeScript, Tailwind v4, 3Dmol |
| `backend/` | Go, Gin |
| `chem-worker/` | Python, FastAPI, RDKit, numpy |
| LLM | polza.ai с личным ключом пользователя |

## Локальная разработка

Создайте окружение в корне репозитория и установите зависимости Python.

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -e ".\chem-worker[dev,api]"
```

Запустите три процесса в отдельных терминалах из корня репозитория.

```powershell
.\.venv\Scripts\python -m uvicorn mapper.api:app --app-dir chem-worker --host 127.0.0.1 --port 8000
```

```powershell
cd backend
go run ./cmd/server
```

```powershell
cd frontend
npm ci
npm run dev
```

UI: `http://127.0.0.1:5173` · API: `:8080` · worker: `:8000`

## API

| Метод | Путь | Назначение |
|-------|------|------------|
| POST | `/api/jobs` | облачное сопоставление (`reactant`, `product`, обязательный `api_key`) |
| POST | `/api/jobs/normalize` | ручная подготовка |
| POST | `/api/jobs/from-mapping` | импорт трёх файлов из GPT (поля `reactant`, `product`, `mapping`) |
| POST | `/api/jobs/:id/candidates/:index` | выбор проверенного варианта по индексу в отчёте |
| POST | `/api/jobs/:id/cancel` | отмена выполняющейся задачи |
| GET | `/api/jobs/:id` | статус |
| GET | `/api/jobs/:id/files/:name` | артефакты |
| GET | `/api/llm` | признак обязательного личного ключа |

## Тесты

```powershell
.\.venv\Scripts\python -m pytest chem-worker/tests -q
```

## CLI

```powershell
$env:PYTHONPATH = "chem-worker"
.\.venv\Scripts\python -m mapper prepare reactant.xyz product.xyz --out prep
.\.venv\Scripts\python -m mapper import reactant_mapped.xyz product_mapped.xyz mapping.json --out result
.\.venv\Scripts\python -m mapper map reactant.xyz product.xyz --out result
```

Команда `map` запрашивает личный ключ Polza без отображения при вводе. Команды `prepare` и `import` работают локально.

## Docker с Redis и MinIO

Основной стек запускается без Redis и MinIO. Для дополнительного профиля используйте:

```powershell
docker compose --profile extras up --build
```
