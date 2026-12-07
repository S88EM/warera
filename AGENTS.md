# Вимоги та правила безпеки проєкту WarEra

Цей файл є обов'язковим контрактом для будь-яких змін у репозиторії. Перед зміною мережевих клієнтів, конфігурації або логіки сканера маркету перевір дотримання всіх пунктів нижче.

---

## 1. Критичні вимоги безпеки проксі та захисту реального IP (Anti-IP-Leak)

Головне правило: **функціонал, який запитує ціни та лоти маркету спорядження (`itemOffer.getItemOffers`, `api6.warera.io`, сесійні cookies), НІКОЛИ не повинен виходити в інтернет з реального IP користувача в обхід проксі.**

1. **Єдина точка входу для маркету спорядження:**
   - Усі запити до ринку спорядження (`itemOffer.getItemOffers` з `WARERA_COOKIE`, `WARERA_X_VID`, `WARERA_X_GR` на `WARERA_EQUIPMENT_API_URL` / `api6.warera.io`) дозволені **виключно** через `WarEraClient.get_equipment_offers()` → `WarEraClient.get_equip_client()` у `api/warera_client.py`.
   - **ЗАБОРОНЕНО** створювати в інших продакшн-модулях (`api/equipment_scanner.py`, `api/equipment_dashboard.py`, `api/equipment_analyzer.py`, `api/sniper_bot.py`, `api/telegram_bot.py`, `api/orchestrator.py` тощо) окремі `httpx.AsyncClient`, `httpx.Client`, `aiohttp.ClientSession`, `requests` або `urllib` для прямих запитів до маркету спорядження.
   - On-demand оновлення цін спорядження (зокрема `_refresh_live_gear_prices()` у `api/equipment_dashboard.py` та сканування в `api/equipment_scanner.py`) **повинні** йти тільки через `WarEraClient.get_equipment_offers()`.

2. **Обов'язковий проксі, fail-closed та ізоляція `trust_env=False` у `api/warera_client.py`:**
   - `WarEraClient.get_equip_client()` **зобов'язаний** завжди передавати `proxy=config.get_market_proxy()` та `trust_env=False`, і **відмовляти у створенні клієнта (fail-closed `RuntimeError`)**, якщо `config.get_market_proxy()` порожній (`None`).
   - `WarEraClient.get_equipment_offers()` **зобов'язаний** одразу повертати `[]` без жодного мережевого запиту, якщо `config.get_market_proxy()` порожній (`None`).
   - `WarEraClient.get_client()` і `api/sync_history.py` **зобов'язані** передавати `proxy=config.get_api_proxy()` та `trust_env=False`.

3. **Розділення `get_market_proxy()` та `get_api_proxy()` у `api/config.py`:**
   - `config.get_market_proxy()` **завжди** повертає `get_warera_proxy()` незалежно від значення `PROXY_MARKET_ONLY`. **ЗАБОРОНЕНО** підміняти його на `get_api_proxy()` або повертати `None`, коли `PROXY_MARKET_ONLY=true`.
   - `config.get_api_proxy()` використовується лише для офіційного API з API-ключем (`WarEraClient.get_client()`, `api/sync_history.py`): при `PROXY_MARKET_ONLY=true` повертає `None` (офіційне API йде напряму), а при `PROXY_MARKET_ONLY=false` — `get_warera_proxy()`.

4. **Захист інфраструктури WARP, SOCKS5 та Kill Switch у Home Assistant Add-on:**
   - Без прямого запиту користувача **ЗАБОРОНЕНО** видаляти, ламати або змінювати за замовчуванням:
     - Опції `use_warp_proxy`, `warera_proxy`, `proxy_market_only`, `require_proxy` у `warera_suite/config.yaml` (`options` і `schema`).
     - Запуск вбудованого Cloudflare WARP SOCKS5 (`wgcf` + `wireproxy` на `127.0.0.1:1080` → `export WARERA_PROXY="socks5://127.0.0.1:1080"`) у `warera_suite/run.sh` та встановлення `wgcf`/`wireproxy` у `warera_suite/Dockerfile`.
     - **Kill Switch (`require_proxy=true`)** у `warera_suite/ha_launcher.py`: перевірку вихідного IP проксі та негайну зупинку (`sys.exit(1)`), якщо проксі не налаштований, недоступний або його IP збігається з прямим IP.
     - Залежність `httpx[socks]` у `api/requirements.txt` та `warera_suite/requirements.txt`.

---

## 2. Правила оновлення кодової бази

- **SSOT (`api/`):** каталог `api/` є єдиним джерелом правди для логіки й шаблонів. Після будь-яких змін у `api/` обов'язково запускати `python sync_suite.py` для синхронізації з `warera_suite/api/`.
- **Секрети:** не хардкодити в код і не комітити API-ключі (`API_key.txt`, `.env`), `WARERA_COOKIE`, `WARERA_X_VID`, `WARERA_X_GR`, проксі-логіни/паролі та токени ботів.

---

## 3. Обов'язкова перевірка перед завершенням будь-якого апдейту

Перед завершенням роботи після будь-яких правок обов'язково запустити:
```bash
pytest tests/ -v
```
Усі тести — особливо `tests/test_proxy_safety.py` — повинні проходити зі статусом `PASSED`. Якщо падає хоча б один тест проксі-безпеки, апдейт вважається зламаним і **не може бути прийнятий** до усунення причини.
