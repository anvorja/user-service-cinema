# user-service-cinema

Perfil de usuario del sistema Cinema: datos de contacto e historial de compras, separado de las credenciales de acceso.

## Responsabilidad

Este servicio posee `cinema_users.users` — el perfil (nombre, teléfono, rol) de cada cuenta, **sin** `password_hash`. Las credenciales y el login viven exclusivamente en `auth-service-cinema` (`cinema_auth`); este servicio nunca las toca.

El perfil se crea/actualiza de forma reactiva: no hay endpoint de registro propio, se puebla al escuchar `user.registered` publicado por `auth-service`. Esto mantiene una única fuente de verdad para el alta de usuarios.

También expone el historial de compras del usuario. Hasta 2026-09-19 lo hacía
leyendo directamente `cinema_booking` (propiedad de `booking-service-cinema`)
en modo solo lectura; ahora delega en `booking-service` vía HTTP interno — ver
"Aislamiento de base de datos por servicio" en `../ARCHITECTURE.md`.

## Stack

FastAPI + SQLAlchemy 2.0 + PostgreSQL (`psycopg2`), Redis (cliente disponible, no crítico para el flujo actual), `aiokafka`, JWT vía `python-jose`. Puerto **8008**.

El esquema de `cinema_users` se crea con `Base.metadata.create_all` al arrancar (no usa Alembic, a diferencia de `booking-service-cinema` — ver `db_asuntos/docDBcambios.md`).

## API

Todos los endpoints bajo `/api/v1/users` requieren JWT (`Authorization: Bearer`), firmado por `auth-service` con RS256 y validado aquí con su clave pública (`JWT_JWKS_URL`), que se guarda en memoria: no se llama a auth en cada petición.

| Método | Ruta | Descripción |
|---|---|---|
| GET | `/me` | Perfil del usuario autenticado |
| PUT | `/me` | Actualizar nombre, apellido o teléfono |
| DELETE | `/me` | Soft-delete del perfil + publica `user.deactivated` |
| PUT | `/me/password` | Cambiar contraseña — delega en `auth-service` vía HTTP, no valida ni almacena nada aquí |
| GET | `/me/purchases` | Historial de compras (vía HTTP interno a `booking-service`, ver Dependencias) |

Además, bajo `/api/v1/users/internal` expone rutas para `admin-service`, protegidas por `X-Internal-Token` (no JWT de usuario final):

| Método | Ruta | Descripción |
|---|---|---|
| GET | `/internal` | Lista/busca usuarios (`skip`, `limit`, `include_inactive`, `search`) |
| GET | `/internal/lookup?email=` | Resuelve email → perfil completo — usado por `admin-service` para autenticación/autorización del panel |
| GET | `/internal/{user_id}` | Detalle de un usuario |
| PATCH | `/internal/{user_id}/toggle` | Activa/desactiva un usuario — publica `user.deactivated` solo al desactivar |

## Eventos Kafka

Ver `../kafka-schemas-cinema/event_contracts_operativos.md` para los contratos completos.

- **Consume** `user.registered` (de `auth-service`) → crea o actualiza el perfil en `cinema_users` (idempotente, `ON CONFLICT DO UPDATE`).
- **Publica** `user.deactivated` (al hacer `DELETE /me`, o al desactivar a alguien vía `PATCH /internal/{user_id}/toggle` desde `admin-service`) → `auth-service` lo consume para bloquear futuros logins en `cinema_auth`.

Ninguno de los dos está detallado como sección propia en `event_contracts_operativos.md` (solo en su tabla de schemas) — son eventos simples de ciclo de vida de usuario, sin la complejidad de la saga de compra.

**Cada evento se valida antes de procesarlo** contra el schema de su topic (`app/kafka/contracts.py`). Si no lo
cumple, va a `<topic>.dlq` con el campo que falló, sin el valor recibido. Se ignoran los campos que el schema no
conoce, para que un productor pueda agregar uno opcional sin romper este servicio. Las copias de
`app/kafka/schemas/` vienen de `kafka-schemas-cinema`: se actualizan allá con `python copias.py`, no a mano aquí.

Los eventos `user.*` que publica llevan el id del usuario como clave: si se desactiva y se reactiva seguido, Kafka
los entrega en ese orden.

## Variables de entorno clave

| Variable | Para qué sirve |
|---|---|
| `DATABASE_URL` | Conexión a `cinema_users`, propia de este servicio |
| `JWT_JWKS_URL` / `JWT_ISSUER` | Dónde `auth-service` publica la clave pública con que se validan los tokens (RS256) y el emisor que se exige |
| `AUTH_SERVICE_URL` | URL de `auth-service`, usada solo por `PUT /me/password` (delega el cambio de contraseña) |
| `BOOKING_SERVICE_URL` | URL de `booking-service`, usada por `GET /me/purchases` (default local: `http://booking-service:8004`) |
| `INTERNAL_SERVICE_TOKEN` | Header `X-Internal-Token`: lo envía al llamar a `booking-service`, y lo exige en sus propias rutas `/internal/*` (llamadas por `admin-service`) |
| `REDIS_URL` | Cliente Redis disponible; no es requisito duro del arranque |
| `KAFKA_ENABLED` / `KAFKA_BOOTSTRAP_SERVERS` / `KAFKA_API_KEY` / `KAFKA_API_SECRET` | Confluent Cloud — ver `../IMPLEMENTATION-GUIDE.md` Fase 3 |
| `BACKEND_CORS_ORIGINS` | Orígenes permitidos, admite lista JSON o CSV |

`AUTH_SERVICE_URL` es un campo requerido (sin default) — si queda vacío el servicio arranca pero `PUT /me/password` falla en runtime. En local debe apuntar a `http://auth-service:8005` (corregido 2026-09-18, ver `../IMPLEMENTATION-GUIDE.md` Fase 0). `BOOKING_SERVICE_URL` sí trae default para local (`http://booking-service:8004`); en producción hay que fijarlo a mano al `.env.production` y al dashboard de Render (URL pública de `booking-service-cinema`), si no `GET /me/purchases` responde `502`.

## Dependencias

- **auth-service** — única llamada HTTP saliente (`PUT /api/v1/auth/password`), y origen del evento `user.registered`.
- **booking-service** — llamada HTTP saliente para `GET /me/purchases` (`GET /api/v1/purchases/internal/users/{id}/purchases`, protegida por `X-Internal-Token`). Antes de 2026-09-19 este servicio leía `cinema_booking` directamente; ver `../ARCHITECTURE.md` ("Aislamiento de base de datos por servicio") para el porqué del cambio.
- **admin-service** — nos llama (`GET/PATCH /internal/*`) para resolver auth/autorización del panel y su CRUD de usuarios. Antes de 2026-09-19 `admin-service` leía `cinema_users` directamente.
- **Confluent Cloud** — productor y consumidor Kafka.

## Correr en local

Standalone:

```bash
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8008
```

Requiere `.env` con al menos `DATABASE_URL` y `AUTH_SERVICE_URL`. Como parte del stack completo, ver `../infra-cinema/docker-compose.yml` y `../IMPLEMENTATION-GUIDE.md` (Fase 4-5) para el flujo de arranque y restauración de datos.

## Pruebas

`tests/` prueba la API de punta a punta: el perfil que crea el evento de auth-service (también para cuentas del escáner), cambios y borrado de la cuenta, tokens que no deben abrir la API, las rutas `/internal` de admin-service y las llamadas a auth-service y booking-service, que se simulan, incluso caídos.

Corren contra un Postgres y un Redis desechables, que se vacían en cada prueba:

```bash
docker run -d --rm --name pruebas-pg -p 127.0.0.1:55432:5432 -e POSTGRES_USER=ci -e POSTGRES_PASSWORD=ci -e POSTGRES_DB=ci postgres:16-alpine
docker run -d --rm --name pruebas-redis -p 127.0.0.1:56379:6379 redis:7-alpine
pip install -r requirements-dev.txt
TEST_DATABASE_URL=postgresql://ci:ci@localhost:55432/ci TEST_REDIS_URL=redis://localhost:56379/15 pytest -q
```

Con `--cov` al final se mide la cobertura, ramas incluidas (`.coveragerc`). El CI la exige: mínimo 80 %, y publica
`coverage.xml` como artefacto «cobertura».

Ignoran `DATABASE_URL`, `REDIS_URL` y el `.env`, y solo aceptan una base llamada `ci` o con `test` en el nombre: nunca tocan la de
desarrollo. En CI corren en el job «Calidad y build», con esos servicios como contenedores del job.

## Trazas

Cada petición recibe un `trace_id` (OpenTelemetry) que sigue por HTTP y por Kafka en el encabezado W3C `traceparent`.
Sale en cada línea de log (`trace_id=…`) y vuelve al cliente en `X-Request-Id`: con él se encuentra la misma compra en
los logs de todos los servicios. Los eventos de la outbox guardan la traza de quien los generó (`trace_context`) y
salen con ella. Cada mensaje que consume se procesa dentro de la traza de quien lo publicó. Con
`OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` (lo pone `infra-cinema/docker-compose.monitoring.yml`) las trazas se envían a
Jaeger; sin ella, el id igual viaja. Código en `app/core/telemetry.py`.

## Llamadas a otros servicios

Las llamadas a otros servicios pasan por `app/core/http.py`: hasta 3 intentos, esperando al azar entre 0 y una cota
que se duplica (0,2 s, 0,4 s; tope 2 s). Una consulta (GET) se repite ante un fallo de red o un 502, 503 o 504; un
cambio, solo si la conexión no llegó a abrirse, porque si el otro servicio lo recibió pudo hacerlo.

## Flujo de trabajo: Gitflow

| Rama        | Sale de   | Entra a (vía PR)         | Método en GitHub | Para |
| ----------- | --------- | ------------------------ | ---------------- | ---- |
| `main`      | —         | —                        | —                | Lo que está en producción. Cada merge es una versión. |
| `develop`   | `main`    | —                        | —                | Integración de lo próximo a publicar. Rama por defecto. |
| `feature/*` | `develop` | `develop`                | **Squash**       | Una funcionalidad o cambio: `feature/mi-cambio`. |
| `release/*` | `develop` | `main` y luego `develop` | **Merge** a `main`; **Squash** a `develop` | Preparar una versión: `release/1.0.0`. Solo ajustes finales. |
| `hotfix/*`  | `main`    | `main` y luego `develop` | **Merge** a `main`; **Squash** a `develop` | Corrección urgente en producción. |

- **Nadie hace push directo** a `main` ni a `develop`: todo entra por pull request, con los checks de CI en verde.
- **En `develop` se usa squash:** cada feature queda como un solo commit con el título del PR.
- **En `main` se usa merge commit:** cada release o hotfix queda visible como una unidad.
- **Todavía no hay releases:** la app no está completa, así que `main` se queda como está hasta el
  primer `release/*`. Desde entonces, cada versión se etiqueta en `main` (`git tag -a v1.0.0`) con
  [versionado semántico](https://semver.org/lang/es/).

```bash
git switch develop && git pull
git switch -c feature/mi-cambio
# ...commits...
git push -u origin feature/mi-cambio   # abrir PR hacia develop → Squash and merge
```

## CI/CD

GitHub Actions (`.github/workflows/`) corre en cada PR hacia `main` o `develop`. Los rulesets exigen
estos checks; si se renombra un job, hay que actualizar `.github/rulesets/*.json`.

| Check | Qué revisa |
| ----- | ---------- |
| `Lint` | Ruff con las reglas de `ruff.toml`. |
| `Calidad y build` | Instala las dependencias, compila todo el código y carga la app con configuración falsa (sin base de datos ni Kafka). |
| `Imagen Docker` | Construye la imagen y comprueba que la app carga dentro de ella, sin red. |

Con cada push a `develop` o `main` (es decir, al fusionar un PR), y solo si pasaron los checks, se
publica en Docker Hub **la misma imagen que se probó** (no se reconstruye):

- `develop` → `<usuario>/user-service-cinema:develop` y `:<sha>`
- `main` → `<usuario>/user-service-cinema:latest` y `:<sha>`

El flujo no despliega en ningún servicio (tampoco en Render): solo publica la imagen.

### Configuración en GitHub (una vez)

- **Rulesets:** `main` y `develop` se protegen importando `.github/rulesets/main.json` y
  `.github/rulesets/develop.json` en *Settings → Rules → Rulesets → Import a ruleset*. Exigen PR, los
  checks de la tabla de arriba, y no permiten borrar la rama ni forzar pushes. `main` solo acepta
  merge commit y `develop` solo squash.
- **Settings → General:** rama por defecto `develop`; permitir merge commits y squash (no rebase);
  activar *Automatically delete head branches*.
- **Secrets** (*Settings → Secrets and variables → Actions*): `DOCKER_USERNAME` y `DOCKER_TOKEN`
  (token de acceso de Docker Hub con permiso de escritura).
