"""
WarEra Suite Task Orchestrator.
Central coordinator for background services:
- Market Scanner Service (EquipmentScannerApp)
- Battle Sniper Worker (Purple Loot Monitoring)
- Clan Tracker Service (Damage & Roster Snapshots)
- Telegram Market Admin Bot
- Telegram Clan Sniper Bot
"""

import asyncio
import logging
import signal
import sys
from typing import Optional, List, Dict, Any

from rich.console import Console

import config

console = Console()
logger = logging.getLogger("WarEraOrchestrator")


class TaskOrchestrator:
    def __init__(
        self,
        enable_market: bool = True,
        enable_sniper: bool = True,
        enable_clan_tracker: bool = True,
        enable_sniper_bot: bool = True,
        enable_web: bool = True,
        web_host: str = "0.0.0.0",
        web_port: int = 8080,
    ):
        self.enable_market = enable_market
        self.enable_sniper = enable_sniper
        self.enable_clan_tracker = enable_clan_tracker
        self.enable_sniper_bot = enable_sniper_bot
        self.enable_web = enable_web
        self.web_host = web_host
        self.web_port = web_port

        self.running = False
        self.market_app = None
        self.sniper_worker = None
        self.clan_tracker = None
        self.donation_monitor = None
        self.sniper_bot = None
        self.web_runner = None
        self.tasks: List[asyncio.Task] = []

    def stop(self, *args):
        """Stops all running services gracefully."""
        if not self.running:
            return
        console.print("\n[bold red]🛑 Отримано команду на зупинку комплексу WarEra Suite...[/bold red]")
        self.running = False

        if self.market_app:
            self.market_app.stop()

        if self.sniper_worker:
            try:
                self.sniper_worker.stop()
            except Exception as e:
                logger.debug(f"Error stopping sniper_worker: {e}")

        if self.clan_tracker:
            try:
                self.clan_tracker.stop()
            except Exception as e:
                logger.debug(f"Error stopping clan_tracker: {e}")

        if self.donation_monitor:
            try:
                self.donation_monitor.stop()
            except Exception as e:
                logger.debug(f"Error stopping donation_monitor: {e}")

        if self.sniper_bot:
            try:
                self.sniper_bot.stop_polling()
            except Exception as e:
                logger.debug(f"Error stopping sniper_bot: {e}")

        for t in self.tasks:
            if not t.done():
                t.cancel()

    async def run(self):
        """Starts all enabled services and waits until stopped."""
        self.running = True
        loop = asyncio.get_running_loop()

        # Handle signals on Unix
        if sys.platform != "win32":
            try:
                for sig in (signal.SIGINT, signal.SIGTERM):
                    loop.add_signal_handler(sig, self.stop)
            except Exception:
                pass

        console.print("=" * 65)
        console.print(f"[bold cyan]🚀 Запуск комплексу WarEra Suite (v{getattr(config, 'APP_VERSION', '1.0')})[/bold cyan]")
        console.print("=" * 65)

        # 1. Initialize Market Scanner App
        if self.enable_market or self.enable_web:
            from equipment_scanner import EquipmentScannerApp
            self.market_app = EquipmentScannerApp()

        # 2. Start Web Dashboard if enabled
        if self.enable_web:
            try:
                import equipment_dashboard
                self.web_runner = await equipment_dashboard.start_web_server(
                    host=self.web_host,
                    port=self.web_port,
                    app_instance=self.market_app,
                )
                console.print(f"[green]✓ Веб-дашборд (aiohttp) запущено на http://{self.web_host}:{self.web_port}[/green]")
            except Exception as e:
                console.print(f"[yellow]⚠️ Не вдалося запустити веб-дашборд: {e}[/yellow]")

        # 3. Market Price Cache Feeder Task
        if self.enable_market and self.market_app:
            market_coro = self.market_app.start(start_web=False)
            self.tasks.append(asyncio.create_task(market_coro, name="market_scanner"))
            console.print("[green]✓ Сервіс кешування цін спорядження активовано.[/green]")

        # 4. Battle Sniper Worker (Purple Drop Monitoring)
        if self.enable_sniper:
            try:
                from battle_sniper_worker import get_sniper_worker
                self.sniper_worker = get_sniper_worker()
                self.tasks.append(asyncio.create_task(self.sniper_worker.start(), name="battle_sniper"))
                console.print("[green]✓ Сервіс Battle Sniper (моніторинг фіолетового дропу) активовано.[/green]")
            except Exception as e:
                console.print(f"[yellow]⚠️ Не вдалося запустити Battle Sniper: {e}[/yellow]")

        # 5. Clan Tracker Service (Damage & Roster Snapshots)
        if self.enable_clan_tracker:
            try:
                from clan_tracker import get_clan_tracker
                self.clan_tracker = get_clan_tracker()
                self.tasks.append(asyncio.create_task(self.clan_tracker.start(), name="clan_tracker"))
                console.print("[green]✓ Сервіс Clan Tracker (періодичний моніторинг клану) активовано.[/green]")
            except Exception as e:
                console.print(f"[yellow]⚠️ Не вдалося запустити Clan Tracker: {e}[/yellow]")

        # 6. Telegram Clan Sniper Bot (for clan members)
        sniper_token = getattr(config, "TELEGRAM_SNIPER_BOT_TOKEN", None)
        if self.enable_sniper_bot and sniper_token:
            try:
                from sniper_bot import SniperBotController
                self.sniper_bot = SniperBotController(token=sniper_token)
                self.tasks.append(asyncio.create_task(self.sniper_bot.start_polling(), name="sniper_bot"))
                console.print("[green]✓ Снайпер Telegram-бот для сокланівців активовано.[/green]")
            except Exception as e:
                console.print(f"[yellow]⚠️ Не вдалося запустити Sniper Bot: {e}[/yellow]")
        elif not self.enable_sniper_bot:
            console.print("[dim]ℹ️ Снайпер Telegram-бот пропущено (вимкнено в налаштуваннях).[/dim]")
        else:
            console.print("[yellow]⚠️ Снайпер Telegram-бот пропущено (TELEGRAM_SNIPER_BOT_TOKEN не задано).[/yellow]")

        # 7. Country Donation Monitor (scheduled 23:59 daily + Sunday weekly reports)
        if getattr(config, "DONATION_MONITOR_ENABLED", False):
            try:
                from donation_service import get_donation_monitor_service
                self.donation_monitor = get_donation_monitor_service()
                self.tasks.append(asyncio.create_task(self.donation_monitor.start(), name="donation_monitor"))
                console.print("[green]✓ Моніторинг донатів у казну країни активовано.[/green]")
            except Exception as e:
                console.print(f"[yellow]⚠️ Не вдалося запустити Donation Monitor: {e}[/yellow]")
        else:
            console.print("[dim]ℹ️ Моніторинг донатів пропущено (DONATION_MONITOR_ENABLED=false).[/dim]")

        console.print("=" * 65 + "\n")

        # Keep running until cancelled or stopped, supervising background tasks
        task_factories = {
            "market_scanner": (lambda: self.market_app.start(start_web=False)) if self.market_app else None,
            "battle_sniper": (lambda: self.sniper_worker.start()) if self.sniper_worker else None,
            "clan_tracker": (lambda: self.clan_tracker.start()) if self.clan_tracker else None,
            "sniper_bot": (lambda: self.sniper_bot.start_polling()) if self.sniper_bot else None,
            "donation_monitor": (lambda: self.donation_monitor.start()) if self.donation_monitor else None,
        }
        restart_counts: Dict[str, int] = {}
        restart_after: Dict[str, float] = {}
        max_restarts = 5

        try:
            loop_time = asyncio.get_running_loop().time
            while self.running:
                await asyncio.sleep(1)
                if not self.running:
                    break
                now_mono = loop_time()
                for idx, task in enumerate(list(self.tasks)):
                    t_name = task.get_name()
                    if not task.done() or task.cancelled():
                        continue
                    exc = task.exception()
                    if exc is None:
                        continue
                    count = restart_counts.get(t_name, 0)
                    logger.error(
                        "Background task '%s' crashed (restart %d/%d): %s",
                        t_name,
                        count,
                        max_restarts,
                        exc,
                        exc_info=(type(exc), exc, exc.__traceback__),
                    )
                    factory = task_factories.get(t_name)
                    if factory is None or count >= max_restarts:
                        continue
                    ready_at = restart_after.get(t_name, 0.0)
                    if now_mono < ready_at:
                        continue
                    backoff = min(60.0, 2.0 * (2 ** count))
                    restart_counts[t_name] = count + 1
                    restart_after[t_name] = now_mono + backoff
                    logger.warning("Restarting crashed task '%s' (attempt %d/%d, next backoff %.0fs).", t_name, count + 1, max_restarts, backoff)
                    self.tasks[idx] = asyncio.create_task(factory(), name=t_name)
        except (asyncio.CancelledError, KeyboardInterrupt):
            pass
        finally:
            self.stop()
            if self.web_runner:
                try:
                    await self.web_runner.cleanup()
                except Exception:
                    pass
            # Wait for tasks to terminate
            if self.tasks:
                await asyncio.gather(*[t for t in self.tasks if not t.done()], return_exceptions=True)
            console.print("[bold red]Роботу всіх сервісів WarEra Suite успішно завершено.[/bold red]")
