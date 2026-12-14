/**
 * WarEra Reactive UI Store (Observer Pattern) & Calculator Strategies (Strategy Pattern)
 */
(function (global) {
    'use strict';

    const THEME_KEY = 'warera_theme';

    function getInitialTheme() {
        try {
            const saved = localStorage.getItem(THEME_KEY);
            if (saved === 'light' || saved === 'dark') return saved;
        } catch (e) { /* ignore */ }
        return 'dark';
    }

    function applyThemeClass(theme) {
        const root = document.documentElement;
        if (theme === 'dark') {
            root.classList.add('dark');
        } else {
            root.classList.remove('dark');
        }
        try {
            localStorage.setItem(THEME_KEY, theme);
        } catch (e) { /* ignore */ }

        document.querySelectorAll('[data-theme-icon]').forEach(icon => {
            icon.className = theme === 'dark'
                ? 'fa-solid fa-sun text-xs text-amber-400'
                : 'fa-solid fa-moon text-xs text-zinc-700';
        });
    }

    // Apply immediately on script load to minimize flash
    applyThemeClass(getInitialTheme());

    /**
     * Lightweight Observer Store
     */
    class ReactiveStore {
        constructor(initialState) {
            this._state = { ...initialState };
            this._listeners = new Map(); // key -> Set<fn>
        }

        getState() {
            return this._state;
        }

        get(key) {
            return this._state[key];
        }

        subscribe(keys, listener) {
            const keyList = Array.isArray(keys) ? keys : [keys];
            keyList.forEach(k => {
                if (!this._listeners.has(k)) this._listeners.set(k, new Set());
                this._listeners.get(k).add(listener);
            });
            return () => {
                keyList.forEach(k => {
                    const set = this._listeners.get(k);
                    if (set) set.delete(listener);
                });
            };
        }

        setState(patch) {
            const changedKeys = [];
            for (const [k, v] of Object.entries(patch)) {
                if (this._state[k] !== v) {
                    this._state[k] = v;
                    changedKeys.push(k);
                }
            }
            if (changedKeys.length === 0) return;

            const notified = new Set();
            changedKeys.forEach(k => {
                const subs = this._listeners.get(k);
                if (subs) {
                    subs.forEach(fn => {
                        if (!notified.has(fn)) {
                            notified.add(fn);
                            try {
                                fn(this._state, changedKeys);
                            } catch (err) {
                                console.error('[WarEraStore] listener error:', err);
                            }
                        }
                    });
                }
            });
        }
    }

    const params = new URLSearchParams(window.location.search);
    const parsedBuff = parseFloat(params.get('buff') || localStorage.getItem('warera_battle_bonus') || '84');

    const store = new ReactiveStore({
        theme: getInitialTheme(),
        battleBuff: isNaN(parsedBuff) ? 84 : parsedBuff,
        activeFilter: params.get('filter') || 'ALL',
        searchQuery: '',
        sortField: params.get('sort') || 'damage_fish',
        sortAsc: params.get('dir') === 'asc',
        viewMode: params.get('view') || localStorage.getItem('warera_clan_view') || (window.innerWidth < 768 ? 'cards' : 'table'),
        selectedFighterIds: new Set(),
        activeTab: window.location.hash === '#report' ? 'report' : 'hq',
        sniperFilters: {
            search: '',
            timing: 'all',
            dmg: '75000',
            type: 'all',
            bounty: 'all'
        }
    });

    store.subscribe('theme', (state) => {
        applyThemeClass(state.theme);
    });

    global.WarEraStore = store;
    global.toggleTheme = function () {
        const next = store.get('theme') === 'dark' ? 'light' : 'dark';
        store.setState({ theme: next });
    };

    /**
     * Strategy Pattern for Unified CalculatorSheet
     * - CurrentStrategy: live HP, Hunger, active buff duration
     * - PlanStrategy: ignores today's damage/buff, accepts simulated HP/Hunger
     */
    const CalculatorStrategies = {
        realtime: {
            id: 'realtime',
            label: 'Зараз',
            badgeText: null,
            showSimInputs: false,
            canSave: true,
            autoLock: true,
            buildQueryParams(ctx) {
                if (ctx.checkEquipped) return '&check_equipped=1';
                if (ctx.forceUnlock) return '&unlock=1';
                if (ctx.isBuildLocked) return '&locked=1';
                return '';
            },
            formatStatusSummary(p, t, best) {
                const deficitStr = t.deficit_damage > 0
                    ? `Залишилося: <b class="text-ui-primary tabular-nums">+${global.formatNumber ? global.formatNumber(t.deficit_damage) : t.deficit_damage}</b>`
                    : `<b class="text-emerald-500 tabular-nums">Ціль виконана</b>`;
                const pillTimeStr = p.has_active_pill
                    ? `Баф: <b class="text-purple-400 tabular-nums">${p.pill_remaining_hours} год</b>`
                    : `Нова пігулка: <b class="text-emerald-400 tabular-nums">8.0 год</b>`;
                const hunger = (p && p.available_hunger !== undefined)
                    ? p.available_hunger
                    : (best && best.available_hunger !== undefined ? best.available_hunger : 0);
                return {
                    left: `Сьогодні: <b class="text-emerald-400 tabular-nums">+${global.formatNumber ? global.formatNumber(p.today_damage) : p.today_damage}</b> · ${deficitStr}`,
                    right: `${pillTimeStr} · Голод: <b class="text-amber-400 tabular-nums">${hunger} од.</b>`
                };
            }
        },
        theoretical: {
            id: 'theoretical',
            label: 'План',
            badgeText: 'Симуляція (На завтра)',
            showSimInputs: true,
            canSave: false,
            autoLock: false,
            buildQueryParams(ctx) {
                const theo = `&theoretical=1&health=${encodeURIComponent(ctx.health)}&hunger=${encodeURIComponent(ctx.hunger)}`;
                return ctx.checkEquipped ? `${theo}&check_equipped=1` : theo;
            },
            formatStatusSummary(p, t, best) {
                const hunger = (p && p.available_hunger !== undefined)
                    ? p.available_hunger
                    : (best && best.available_hunger !== undefined ? best.available_hunger : 0);
                return {
                    left: `Режим симуляції · <span class="text-ui-secondary">Сьогоднішня шкода ігнорується</span>`,
                    right: `Нова пігулка: <b class="text-purple-400 tabular-nums">8.0 год</b> · Голод: <b class="text-amber-400 tabular-nums">${hunger} од.</b>`
                };
            }
        }
    };

    global.CalculatorStrategies = CalculatorStrategies;
})(window);
