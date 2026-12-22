import asyncio
import logging
import signal
import sys
from datetime import datetime
from typing import Optional, List, Dict, Any
from rich.console import Console

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

import config
from warera_api import WarEraAPI
from equipment_data import get_items_for_qualities, ALL_QUALITIES, QUALITY_TIERS

console = Console()

class EquipmentScannerApp:
    def __init__(self):
        self.api = WarEraAPI()
        self.running = True
        self.is_paused = False
        self.scan_interval = config.EQUIPMENT_SCAN_INTERVAL
        self.active_qualities = list(config.EQUIPMENT_QUALITIES)
        self.equipment_list = list(config.EQUIPMENT_TO_MONITOR)
        self.last_scan_time = None
        self.cycle_count = 0
        self.wake_event = asyncio.Event()

        # In-memory market offers cache (feeds market_cheapest_cache.json for GearOptimizer)
        self.latest_market_offers = {}
        self.event_loop = None
        self.web_started = False

    def set_scan_interval(self, seconds: int):
        self.scan_interval = max(1, int(seconds))
        console.print(f"[bold cyan]⏱ Інтервал сканування змінено на {self.scan_interval} сек.[/bold cyan]")
        self.wake_event.set()

    def set_qualities(self, qualities: list):
        clean = [q for q in ALL_QUALITIES if q in qualities]
        if not clean:
            clean = ["mythic"]
        self.active_qualities = clean
        self.equipment_list = get_items_for_qualities(self.active_qualities)
        console.print(f"[bold cyan]💎 Активні якості оновлено: {', '.join(self.active_qualities)} ({len(self.equipment_list)} предметів)[/bold cyan]")
        self.wake_event.set()

    def toggle_quality(self, quality: str) -> bool:
        quality = quality.lower()
        if quality in self.active_qualities:
            if len(self.active_qualities) <= 1:
                return True
            self.active_qualities.remove(quality)
            is_enabled = False
        else:
            self.active_qualities.append(quality)
            is_enabled = True

        self.equipment_list = get_items_for_qualities(self.active_qualities)
        console.print(f"[bold cyan]💎 Якість '{quality}' {'увімкнено 🟢' if is_enabled else 'вимкнено ⚪'}. Предметів у сканері: {len(self.equipment_list)}[/bold cyan]")
        self.wake_event.set()
        return is_enabled

    def get_status(self) -> dict:
        return {
            "version": config.APP_VERSION,
            "running": self.running,
            "paused": self.is_paused,
            "scan_interval": self.scan_interval,
            "cycle_count": self.cycle_count,
            "last_scan_time": self.last_scan_time or "--:--:--",
            "active_qualities": self.active_qualities,
            "monitored_items_count": len(self.equipment_list),
        }

    def get_market_offers(self, item_code: Optional[str] = None):
        if item_code:
            return self.latest_market_offers.get(item_code, [])
        return {k: len(v) for k, v in self.latest_market_offers.items()}

    def resume(self):
        self.is_paused = False
        self.wake_event.set()

    def pause(self):
        self.is_paused = True
        self.wake_event.set()

    def stop(self, *args):
        console.print("\n[bold red]Отримано сигнал зупинки сканера спорядження...[/bold red]")
        self.running = False
        self.wake_event.set()

    async def trigger_manual_scan(self):
        """Trigger an immediate cache refresh on demand."""
        console.print("[cyan]🔍 Запуск позачергового оновлення кешу ринку...[/cyan]")
        await self.run_scan_cycle(self.cycle_count + 1)

    async def run_scan_cycle(self, cycle_num: int) -> int:
        now_str = datetime.now().strftime("%H:%M:%S")
        self.last_scan_time = now_str
        self.cycle_count = cycle_num
        items = self.equipment_list or config.EQUIPMENT_TO_MONITOR

        async def fetch_item(item_code):
            try:
                offers = await self.api.get_equipment_offers(item_code, limit=12)
                return item_code, offers, None
            except Exception as e:
                return item_code, None, str(e)

        tasks = [fetch_item(code) for code in items]
        results = await asyncio.gather(*tasks)

        for item_code, offers, err in results:
            if err or not offers:
                continue

            self.latest_market_offers[item_code] = offers

        # Persist top-12 cheapest active offers for T3-T6 & consumables into persistent JSON cache
        try:
            from market_cache import save_market_cheapest_cache
            consumable_prices = await self.api.get_prices()
            save_market_cheapest_cache(self.latest_market_offers, consumable_prices, limit_per_item=12)
        except Exception as cache_err:
            console.print(f"[dim yellow]⚠️ Помилка оновлення кешу ринку: {cache_err}[/dim yellow]")

        status_msg = f"[dim][{now_str}][/dim] Оновлено кеш ринку #{cycle_num} ({len(items)} кат.)."
        console.print(status_msg)
        return 0

    async def start(self, start_web: bool = True):
        self.event_loop = asyncio.get_running_loop()

        # Start Web Dashboard (Ingress & local browser)
        if start_web and getattr(config, "ENABLE_WEB_DASHBOARD", True) and not self.web_started:
            try:
                import equipment_dashboard
                equipment_dashboard.start_dashboard(
                    host=getattr(config, "WEB_DASHBOARD_HOST", "0.0.0.0"),
                    port=getattr(config, "WEB_DASHBOARD_PORT", 8080),
                    app_instance=self,
                    loop=self.event_loop
                )
                self.web_started = True
            except Exception as e:
                console.print(f"[yellow]⚠️ Не вдалося запустити Web Dashboard: {e}[/yellow]")

        console.print("\n" + "=" * 65)
        console.print(f"[bold cyan]   WARERA EQUIPMENT SCANNER v{config.APP_VERSION}[/bold cyan]")
        console.print("=" * 65)
        console.print(f"⏱ Інтервал оновлення кешу ринку: [bold]{self.scan_interval} сек[/bold]")
        console.print("📱 Сповіщення про дешеві речі: [yellow]Вимкнено (лише підбір білда на сайті)[/yellow]")
        
        items_str = ", ".join(config.EQUIPMENT_TO_MONITOR)
        console.print(f"⚔️ Категорії ({len(config.EQUIPMENT_TO_MONITOR)}): [bold]{items_str}[/bold]")
        console.print("=" * 65 + "\n")

        console.print("[bold green]Сканер спорядження запущено! Натисніть Ctrl+C для зупинки.[/bold green]\n")

        if sys.platform != "win32":
            try:
                loop = asyncio.get_running_loop()
                for sig in (signal.SIGINT, signal.SIGTERM):
                    loop.add_signal_handler(sig, self.stop)
            except Exception:
                pass

        cycle = 0
        try:
            while self.running:
                if not self.is_paused:
                    cycle += 1
                    await self.run_scan_cycle(cycle)
                    for _ in range(self.scan_interval):
                        if not self.running or self.wake_event.is_set():
                            break
                        await asyncio.sleep(1)
                    self.wake_event.clear()
                else:
                    try:
                        await asyncio.wait_for(self.wake_event.wait(), timeout=2.0)
                    except asyncio.TimeoutError:
                        pass
                    self.wake_event.clear()
        except (asyncio.CancelledError, KeyboardInterrupt):
            pass
        finally:
            self.running = False
            await self.api.close()
            console.print("[bold red]Роботу сканера спорядження завершено.[/bold red]")

if __name__ == "__main__":
    app = EquipmentScannerApp()
    try:
        asyncio.run(app.start())
    except KeyboardInterrupt:
        pass
