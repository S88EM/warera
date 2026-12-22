/**
 * WarEra — Black Mace • Штаб (HQ, Звіт, Unified CalculatorSheet)
 * Uses WarEraStore (Observer) and CalculatorStrategies (Strategy).
 */
let clanData = null;
let lastFetchTimestamp = 0;
let previousPillStatuses = {};
let recentlyChangedUsers = new Set();

const store = window.WarEraStore;
const Strategies = window.CalculatorStrategies;

// ==================== STATE SYNC & REACTIVE SUBSCRIPTIONS ====================
function syncStateToUrl() {
    try {
        const s = store.getState();
        const url = new URL(window.location.href);
        url.searchParams.set('buff', String(s.battleBuff));
        if (s.activeFilter && s.activeFilter !== 'ALL') url.searchParams.set('filter', s.activeFilter);
        else url.searchParams.delete('filter');
        if (s.sortField && s.sortField !== 'damage_fish') url.searchParams.set('sort', s.sortField);
        else url.searchParams.delete('sort');
        if (s.sortAsc) url.searchParams.set('dir', 'asc');
        else url.searchParams.delete('dir');
        if (s.viewMode) url.searchParams.set('view', s.viewMode);
        url.hash = s.activeTab === 'report' ? '#report' : '';
        window.history.replaceState({}, '', url.toString());
    } catch (e) { /* ignore */ }
}

store.subscribe('battleBuff', (s) => {
    try { localStorage.setItem('warera_battle_bonus', String(s.battleBuff)); } catch (e) {}
    const bInput = document.getElementById('battleBonusInput');
    if (bInput && document.activeElement !== bInput) bInput.value = s.battleBuff;
    updateTopBonusButtonsUI();
    syncStateToUrl();
    updateClanSalvoStats();
    renderMembersTable();
    updateSalvoPlannerBar();
});

store.subscribe(['activeFilter', 'searchQuery', 'sortField', 'sortAsc'], () => {
    updateFilterChipsUI();
    updateSortControls();
    syncStateToUrl();
    renderMembersTable();
});

store.subscribe('viewMode', (s) => {
    try { localStorage.setItem('warera_clan_view', s.viewMode); } catch (e) {}
    updateViewModeUI();
    syncStateToUrl();
    renderMembersTable();
});

store.subscribe('selectedFighterIds', () => {
    updateSalvoPlannerBar();
});

store.subscribe('activeTab', (s) => {
    applyClanViewUI(s.activeTab);
    syncStateToUrl();
});

// ==================== NAVIGATION (ШТАБ / ЗВІТ) ====================
function switchClanView(tab) {
    store.setState({ activeTab: tab === 'report' ? 'report' : 'hq' });
}

function applyClanViewUI(tab) {
    const hqEl = document.getElementById('hqView');
    const repEl = document.getElementById('reportView');
    const navHQ = document.getElementById('navTabHQ');
    const navRep = document.getElementById('navTabReport');
    const mobHQ = document.getElementById('mobileTabHQ');
    const mobRep = document.getElementById('mobileTabReport');

    const isReport = tab === 'report';
    if (hqEl) hqEl.classList.toggle('hidden', isReport);
    if (repEl) repEl.classList.toggle('hidden', !isReport);

    if (navHQ) navHQ.classList.toggle('active', !isReport);
    if (navRep) navRep.classList.toggle('active', isReport);
    if (mobHQ) mobHQ.classList.toggle('active', !isReport);
    if (mobRep) mobRep.classList.toggle('active', isReport);

    if (isReport && clanData) {
        renderReportView();
    }
}

// ==================== FRESHNESS TIMER ====================
function updateFreshnessTimer() {
    const el = document.getElementById('liveFreshnessText');
    if (!el) return;
    if (!lastFetchTimestamp) {
        el.innerText = 'Оновлення...';
        return;
    }
    const sec = Math.max(0, Math.floor((Date.now() - lastFetchTimestamp) / 1000));
    if (sec < 60) el.innerText = `${sec}с тому`;
    else el.innerText = `${Math.floor(sec / 60)}хв тому`;
}
setInterval(updateFreshnessTimer, 1000);

// ==================== SALVO CALCULATIONS ====================
function getCustomFishSalvo(m) {
    const buff = store.get('battleBuff');
    const unbuffedHit = m.unbuffed_hit_dmg || (m.avg_dmg_per_hit ? Math.round(m.avg_dmg_per_hit / 1.50) : 0);
    return Math.round((m.pill_fish_hits || 0) * unbuffedHit * (1.0 + buff / 100.0));
}

function getCustomSteakSalvo(m) {
    const buff = store.get('battleBuff');
    const unbuffedHit = m.unbuffed_hit_dmg || (m.avg_dmg_per_hit ? Math.round(m.avg_dmg_per_hit / 1.50) : 0);
    return Math.round((m.pill_full_hits || 0) * unbuffedHit * (1.0 + buff / 100.0));
}

function getCustomInstantFishSalvo(m) {
    const buff = store.get('battleBuff');
    const unbuffedHit = m.unbuffed_hit_dmg || (m.avg_dmg_per_hit ? Math.round(m.avg_dmg_per_hit / 1.50) : 0);
    return Math.round((m.pill_instant_fish_hits || m.pill_instant_hits || 0) * unbuffedHit * (1.0 + buff / 100.0));
}

function getCustomRegenFishSalvo(m) {
    const buff = store.get('battleBuff');
    const unbuffedHit = m.unbuffed_hit_dmg || (m.avg_dmg_per_hit ? Math.round(m.avg_dmg_per_hit / 1.50) : 0);
    return Math.round((m.pill_regen_fish_hits || m.pill_regen_hits || 0) * unbuffedHit * (1.0 + buff / 100.0));
}

function updateTopBonusButtonsUI() {
    const buff = store.get('battleBuff');
    [50, 65, 80, 84, 100].forEach(val => {
        const btn = document.getElementById(`topBonusBtn_${val}`);
        if (!btn) return;
        btn.classList.toggle('active', Math.abs(buff - val) < 0.01);
    });
}

function updateCustomBattleBonus(val) {
    const num = parseFloat(val);
    store.setState({ battleBuff: isNaN(num) ? 0 : Math.max(0, num) });
}

function setBattleBonus(val) {
    const bInput = document.getElementById('battleBonusInput');
    if (bInput) bInput.value = val;
    store.setState({ battleBuff: val });
}

function updateClanSalvoStats() {
    if (!clanData || !clanData.members) return;
    const s = clanData.summary;

    const dynamicClanSalvo = clanData.members.reduce((acc, m) => {
        if (m.build_type === 'ECO') return acc;
        if (m.pill_status === 'ACTIVE') return acc + getCustomInstantFishSalvo(m) + getCustomRegenFishSalvo(m);
        if (m.pill_status === 'READY') return acc + getCustomFishSalvo(m);
        if (m.pill_status === 'COOLDOWN') return acc + (m.can_drink_before_reset ? getCustomFishSalvo(m) : 0);
        return acc;
    }, 0);

    const elSalvo = document.getElementById('statClanSalvo');
    if (elSalvo) elSalvo.innerText = `~${formatMillions(dynamicClanSalvo || s.clan_pill_available_salvo || 0)}`;

    const dynamicInstantSalvo = clanData.members.reduce((acc, m) => acc + (m.pill_status === 'ACTIVE' ? getCustomInstantFishSalvo(m) : 0), 0);
    const elInstant = document.getElementById('statInstantSalvo');
    if (elInstant) elInstant.innerText = `~${formatMillions(dynamicInstantSalvo || s.clan_pill_instant_fish_salvo || s.clan_pill_instant_salvo || 0)}`;

    const dynamicRegenSalvo = clanData.members.reduce((acc, m) => acc + (m.pill_status === 'ACTIVE' ? getCustomRegenFishSalvo(m) : 0), 0);
    const elRegen = document.getElementById('statRegenSalvo');
    if (elRegen) elRegen.innerText = `~${formatMillions(dynamicRegenSalvo || s.clan_pill_regen_fish_salvo || s.clan_pill_regen_salvo || 0)}`;

    const readyMembers = clanData.members.filter(m => m.pill_status === 'READY');
    const dynamicReadySalvo = readyMembers.reduce((acc, m) => acc + getCustomFishSalvo(m), 0);
    const elReady = document.getElementById('statReadySalvo');
    if (elReady) elReady.innerText = `~${formatMillions(dynamicReadySalvo || s.clan_pill_ready_salvo || 0)}`;
    const elReadyCount = document.getElementById('statReadyCount');
    if (elReadyCount) elReadyCount.innerText = readyMembers.length;
}

// ==================== DATA LOADING ====================
async function loadClanData(isManual = false) {
    const icon = document.getElementById('refreshIcon');
    if (icon) icon.classList.add('fa-spin');

    try {
        const urlParams = new URLSearchParams(window.location.search);
        const muParam = urlParams.get('mu') || '';
        const basePath = window.location.pathname.replace(/\/(clan(\.html)?|index\.html)?\/?$/, '');
        const cleanEndpoint = `api/clan${muParam ? `?mu=${encodeURIComponent(muParam)}` : ''}`;
        const apiUrl = basePath ? `${basePath}/${cleanEndpoint}` : `/${cleanEndpoint}`;

        const resp = await fetch(apiUrl);
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const contentType = resp.headers.get('content-type') || '';
        if (!contentType.includes('application/json')) {
            throw new Error('Сервер повернув HTML замість JSON');
        }
        const data = await resp.json();
        if (data.status !== 'ok') throw new Error(data.message || 'Помилка завантаження');

        const nextChanged = new Set();
        if (Object.keys(previousPillStatuses).length > 0 && Array.isArray(data.members)) {
            data.members.forEach(m => {
                const prev = previousPillStatuses[m.username];
                if (prev && prev !== m.pill_status) nextChanged.add(m.username);
            });
        }
        if (Array.isArray(data.members)) {
            const nextMap = {};
            data.members.forEach(m => { nextMap[m.username] = m.pill_status; });
            previousPillStatuses = nextMap;
        }
        recentlyChangedUsers = nextChanged;
        lastFetchTimestamp = Date.now();
        updateFreshnessTimer();

        clanData = data;
        const bInput = document.getElementById('battleBonusInput');
        if (bInput) bInput.value = store.get('battleBuff');
        updateTopBonusButtonsUI();
        renderClanHeader();
        updateFilterChipsUI();
        updateViewModeUI();
        renderMembersTable();

        if (store.get('activeTab') === 'report') {
            renderReportView();
        }
        if (isManual) showToast('Дані клану оновлено!');
    } catch (err) {
        console.error('Failed to load clan data:', err);
        showToast(`Помилка: ${err.message}`, false);
    } finally {
        if (icon) icon.classList.remove('fa-spin');
    }
}

function renderClanHeader() {
    if (!clanData) return;
    const mu = clanData.mu;
    const s = clanData.summary;

    const elName = document.getElementById('clanName');
    if (elName) elName.innerText = mu.name || 'Black Mace';
    const elTitle = document.getElementById('headerClanTitle');
    if (elTitle) elTitle.innerText = `${mu.name || 'Black Mace'} • Штаб`;

    const avatarEl = document.getElementById('headerClanAvatar');
    if (avatarEl && mu.avatar_url) avatarEl.src = mu.avatar_url;

    const tierEl = document.getElementById('clanTierBadge');
    if (tierEl) tierEl.innerText = (mu.weekly_tier || 'Platinum').toUpperCase();
    const rankEl = document.getElementById('clanRankBadge');
    if (rankEl) rankEl.innerText = `Ранг #${mu.weekly_rank || '--'}`;

    const upgEl = document.getElementById('clanUpgrades');
    if (upgEl) upgEl.innerHTML = `<i class="fa-solid fa-landmark text-ui-muted mr-1.5"></i>Штаб: ${mu.headquarters_level} рів. · Казарми: ${mu.dormitories_level} рів.`;
    const wealthEl = document.getElementById('clanWealth');
    if (wealthEl) wealthEl.innerHTML = `<i class="fa-solid fa-coins text-amber-400 mr-1.5"></i>Казна: ${formatNumber(Math.round(mu.wealth))} Coins`;

    updateClanSalvoStats();

    const elToday = document.getElementById('statClanToday');
    if (elToday) elToday.innerText = s.clan_today_damage > 0 ? `+${formatMillions(s.clan_today_damage)}` : '0';
    const elYest = document.getElementById('statClanYesterday');
    if (elYest) elYest.innerText = s.clan_yesterday_damage > 0 ? formatMillions(s.clan_yesterday_damage) : '—';

    // Secondary Accordion KPIs
    const elWar = document.getElementById('statWarCount');
    if (elWar) elWar.innerText = `${s.war_count} ${pluralizeUk(s.war_count, 'боєць', 'бійці', 'бійців')}`;
    const elWarSub = document.getElementById('statWarSub');
    if (elWarSub) elWarSub.innerText = `${s.total_members} всього`;

    const elPill = document.getElementById('statPillActive');
    if (elPill) elPill.innerText = `${s.pill_active_count} актив.`;
    const elPillSub = document.getElementById('statPillSub');
    if (elPillSub) elPillSub.innerText = `${s.pill_ready_count} ${pluralizeUk(s.pill_ready_count, 'готовий', 'готові', 'готові')}`;

    const elEco = document.getElementById('statEcoCount');
    if (elEco) elEco.innerText = `${s.eco_count + s.hybrid_count}`;
    const elEcoSub = document.getElementById('statEcoSub');
    if (elEcoSub) elEcoSub.innerText = `${s.eco_count} ${pluralizeUk(s.eco_count, 'еко-акаунт', 'еко-акаунти', 'еко-акаунтів')} · ${s.hybrid_count} ${pluralizeUk(s.hybrid_count, 'гібрид', 'гібриди', 'гібридів')}`;

    const elOnline = document.getElementById('statOnlineCount');
    if (elOnline) elOnline.innerText = `${s.online_24h_count} ${pluralizeUk(s.online_24h_count, 'активний', 'активні', 'активних')}`;
    const elAfk = document.getElementById('statAfkSub');
    if (elAfk) elAfk.innerText = `${s.afk_count} інактив`;

    // Filter chip counters
    const setCnt = (id, val) => { const e = document.getElementById(id); if (e) e.innerText = val; };
    setCnt('cntAll', s.total_members);
    setCnt('cntPillReady', s.pill_ready_count);
    setCnt('cntPillActive', s.pill_active_count);
    setCnt('cntPillCooldown', s.pill_cooldown_count);
    setCnt('cntWar', s.war_count);
    setCnt('cntHybrid', s.hybrid_count);
    setCnt('cntEco', s.eco_count);
    setCnt('cntAfk', s.afk_count);
}

// ==================== FILTERS, SORT, VIEW MODE ====================
function toggleKpiFilter(f) {
    const cur = store.get('activeFilter');
    store.setState({ activeFilter: cur === f ? 'ALL' : f });
}

function setFilter(f) {
    store.setState({ activeFilter: f });
}

function updateFilterChipsUI() {
    const f = store.get('activeFilter');
    ['ALL', 'PILL_READY', 'PILL_ACTIVE', 'PILL_COOLDOWN', 'WAR', 'HYBRID', 'ECO', 'AFK'].forEach(key => {
        const btn = document.getElementById(`filter${key}`);
        if (btn) btn.classList.toggle('active', f === key);
    });
}

function onSearchInput(val) {
    store.setState({ searchQuery: val });
}

function sortRoster(field) {
    const cur = store.get('sortField');
    if (cur === field) {
        store.setState({ sortAsc: !store.get('sortAsc') });
    } else {
        store.setState({ sortField: field, sortAsc: field === 'name' || field === 'online' });
    }
}

function changeSort(field) {
    store.setState({ sortField: field, sortAsc: field === 'name' || field === 'online' });
}

function toggleSortOrder() {
    store.setState({ sortAsc: !store.get('sortAsc') });
}

function updateSortControls() {
    const s = store.getState();
    const sel = document.getElementById('sortSelect');
    if (sel) sel.value = s.sortField;
    const icon = document.getElementById('sortOrderIcon');
    if (icon) {
        icon.className = s.sortAsc
            ? 'fa-solid fa-arrow-up-short-wide text-xs'
            : 'fa-solid fa-arrow-down-wide-short text-xs';
    }
}

function setViewMode(mode) {
    store.setState({ viewMode: mode });
}

function updateViewModeUI() {
    const mode = store.get('viewMode');
    const tblSec = document.getElementById('clanTableSection');
    const crdSec = document.getElementById('clanCardsSection');
    const btnC = document.getElementById('viewCardsBtn');
    const btnT = document.getElementById('viewTableBtn');

    if (mode === 'cards') {
        if (tblSec) tblSec.classList.add('hidden');
        if (crdSec) crdSec.classList.remove('hidden');
    } else {
        if (tblSec) tblSec.classList.remove('hidden');
        if (crdSec) crdSec.classList.add('hidden');
    }
    if (btnC) btnC.classList.toggle('bg-ui-card', mode === 'cards');
    if (btnC) btnC.classList.toggle('text-ui-primary', mode === 'cards');
    if (btnT) btnT.classList.toggle('bg-ui-card', mode === 'table');
    if (btnT) btnT.classList.toggle('text-ui-primary', mode === 'table');
}

// ==================== BULK SELECTION BAR ====================
function toggleMemberSelection(username, checked) {
    const next = new Set(store.get('selectedFighterIds'));
    if (checked) next.add(username);
    else next.delete(username);
    store.setState({ selectedFighterIds: next });
}

function toggleSelectAll(checked) {
    const visible = getFilteredAndSortedMembers();
    const next = new Set(store.get('selectedFighterIds'));
    visible.forEach(m => {
        if (checked) next.add(m.username);
        else next.delete(m.username);
    });
    store.setState({ selectedFighterIds: next });
    renderMembersTable();
}

function clearSelectedMembers() {
    store.setState({ selectedFighterIds: new Set() });
    const selAll = document.getElementById('selectAllCheckbox');
    if (selAll) selAll.checked = false;
    renderMembersTable();
}

function updateSalvoPlannerBar() {
    const bar = document.getElementById('salvoPlannerBar');
    if (!bar) return;
    const selected = store.get('selectedFighterIds');
    if (!clanData || selected.size === 0) {
        bar.classList.add('hidden');
        return;
    }
    bar.classList.remove('hidden');
    let totalFish = 0;
    let totalInstant = 0;
    clanData.members.forEach(m => {
        if (selected.has(m.username)) {
            totalFish += getCustomFishSalvo(m);
            if (m.pill_status === 'ACTIVE') totalInstant += getCustomInstantFishSalvo(m);
        }
    });
    document.getElementById('salvoSelectedCount').innerText = selected.size;
    document.getElementById('salvoSelectedFish').innerText = `~${formatMillions(totalFish)}`;
    document.getElementById('salvoSelectedInstant').innerText = `~${formatMillions(totalInstant)}`;
}

function copySelectedSalvoPing() {
    const selected = store.get('selectedFighterIds');
    if (!clanData || selected.size === 0) return;
    const chosen = clanData.members.filter(m => selected.has(m.username));
    const totalFish = chosen.reduce((a, m) => a + getCustomFishSalvo(m), 0);
    const buff = store.get('battleBuff');
    const names = chosen.map(m => `@${m.username}`).join(' ');
    const text = `⚔️ **Плановий залп (${chosen.length} ${pluralizeUk(chosen.length, 'боєць', 'бійці', 'бійців')} · ~${formatMillions(totalFish)} під +${buff}%)**\n${names}`;
    copyToClipboard(text, 'Пінг скопійовано у буфер!');
}

// ==================== ROSTER RENDERING ====================
function getFilteredAndSortedMembers() {
    if (!clanData || !clanData.members) return [];
    const s = store.getState();
    let list = [...clanData.members];

    if (s.activeFilter === 'WAR') list = list.filter(m => m.build_type === 'WAR');
    else if (s.activeFilter === 'ECO') list = list.filter(m => m.build_type === 'ECO');
    else if (s.activeFilter === 'HYBRID') list = list.filter(m => m.build_type === 'HYBRID');
    else if (s.activeFilter === 'PILL_ACTIVE') list = list.filter(m => m.pill_status === 'ACTIVE');
    else if (s.activeFilter === 'PILL_READY') list = list.filter(m => m.pill_status === 'READY');
    else if (s.activeFilter === 'PILL_COOLDOWN') list = list.filter(m => m.pill_status === 'COOLDOWN');
    else if (s.activeFilter === 'AFK') list = list.filter(m => m.is_afk);

    const q = (s.searchQuery || '').trim().toLowerCase();
    if (q) list = list.filter(m => m.username.toLowerCase().includes(q));

    list.sort((a, b) => {
        let vA, vB;
        if (s.sortField === 'name') { vA = a.username.toLowerCase(); vB = b.username.toLowerCase(); }
        else if (s.sortField === 'build') { vA = a.war_ratio; vB = b.war_ratio; }
        else if (s.sortField === 'pill') { vA = a.pill_status; vB = b.pill_status; }
        else if (s.sortField === 'today') { vA = a.today_damage || 0; vB = b.today_damage || 0; }
        else if (s.sortField === 'yesterday') { vA = a.yesterday_damage || 0; vB = b.yesterday_damage || 0; }
        else if (s.sortField === 'weekly') { vA = a.weekly_damage || 0; vB = b.weekly_damage || 0; }
        else if (s.sortField === 'online') { vA = a.hours_offline; vB = b.hours_offline; }
        else if (s.sortField === 'damage') { vA = getCustomSteakSalvo(a); vB = getCustomSteakSalvo(b); }
        else { vA = getCustomFishSalvo(a); vB = getCustomFishSalvo(b); }

        if (vA < vB) return s.sortAsc ? -1 : 1;
        if (vA > vB) return s.sortAsc ? 1 : -1;
        return 0;
    });
    return list;
}

function getPillUiMeta(m) {
    if (m.pill_status === 'ACTIVE') {
        return { cls: 'bg-purple-500/10 text-purple-400 border-purple-500/30', dot: 'bg-purple-400' };
    }
    if (m.pill_status === 'READY') {
        return { cls: 'bg-emerald-500/10 text-emerald-400 border-emerald-500/30', dot: 'bg-emerald-400' };
    }
    if (m.pill_status === 'COOLDOWN') {
        return { cls: 'bg-red-500/10 text-red-400 border-red-500/30', dot: 'bg-red-400' };
    }
    return { cls: 'bg-ui-muted text-ui-muted border-ui', dot: 'bg-zinc-500' };
}

function renderProgressBars(m) {
    const hpCurr = Math.round(m.health_curr ?? 0);
    const hpMax = Math.max(1, Math.round(m.health_max ?? 100));
    const hpPct = Math.min(100, Math.max(0, Math.round((hpCurr / hpMax) * 100)));
    const hpColor = hpPct < 30 ? 'bg-red-500' : 'bg-emerald-500';

    const hunCurr = Number((m.hunger_curr ?? 0).toFixed(1));
    const hunMax = Math.max(1, Number((m.hunger_max ?? 10).toFixed(1)));
    const hunPct = Math.min(100, Math.max(0, Math.round((hunCurr / hunMax) * 100)));

    return `
        <div class="space-y-1 min-w-[110px]">
            <div class="flex items-center justify-between text-[10px] tabular-nums text-ui-secondary">
                <span>HP ${hpCurr}/${hpMax}</span>
                <span>${hpPct}%</span>
            </div>
            <div class="w-full h-1.5 rounded-full bg-ui-muted overflow-hidden">
                <div class="${hpColor} h-full rounded-full" style="width:${hpPct}%"></div>
            </div>
            <div class="flex items-center justify-between text-[10px] tabular-nums text-ui-secondary">
                <span>Голод ${hunCurr}/${hunMax}</span>
                <span>${hunPct}%</span>
            </div>
            <div class="w-full h-1.5 rounded-full bg-ui-muted overflow-hidden">
                <div class="bg-amber-400 h-full rounded-full" style="width:${hunPct}%"></div>
            </div>
        </div>
    `;
}

function renderTableRow(m) {
    const fishSalvo = getCustomFishSalvo(m);
    const isSelected = store.get('selectedFighterIds').has(m.username);
    const pillUi = getPillUiMeta(m);
    const onlineDot = m.hours_offline >= 24 ? 'bg-red-500' : (m.hours_offline >= 3 ? 'bg-amber-400' : 'bg-emerald-400');

    return `
        <tr class="hover:bg-ui-hover/60 transition-colors">
            <td class="p-2.5 text-center">
                <input type="checkbox" ${isSelected ? 'checked' : ''} data-user="${encodeURIComponent(m.username)}" onchange="toggleMemberSelection(decodeURIComponent(this.dataset.user), this.checked)" class="rounded border-zinc-600 bg-transparent text-emerald-500 focus:ring-0 cursor-pointer">
            </td>
            <td class="p-2.5 whitespace-nowrap">
                <div class="flex items-center gap-2.5">
                    <div class="relative shrink-0">
                        <div class="w-8 h-8 rounded-lg bg-ui-muted border border-ui overflow-hidden flex items-center justify-center">
                            ${m.avatar_url ? `<img src="${m.avatar_url}" class="w-full h-full object-cover">` : `<span class="text-xs font-bold">${m.username.charAt(0)}</span>`}
                        </div>
                        <span class="absolute -bottom-0.5 -right-0.5 w-2.5 h-2.5 rounded-full ${onlineDot} border-2 border-[var(--bg-card)]" title="${m.last_seen_label}"></span>
                    </div>
                    <div>
                        <div class="font-semibold text-xs flex items-center gap-1.5">
                            <span>${m.username}</span>
                            <span class="text-[10px] px-1.5 py-0.5 rounded bg-ui-muted text-ui-secondary tabular-nums">Lv.${m.level}</span>
                        </div>
                        <div class="text-[10px] text-ui-muted">${m.build_label} · ${m.last_seen_label}</div>
                    </div>
                </div>
            </td>
            <td class="p-2.5">${renderProgressBars(m)}</td>
            <td class="p-2.5 whitespace-nowrap">
                <span class="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-md text-[11px] border font-medium ${pillUi.cls}">
                    <span class="w-1.5 h-1.5 rounded-full ${pillUi.dot}"></span>
                    <span>${m.pill_label}</span>
                </span>
                <div class="text-[10px] text-ui-muted tabular-nums mt-0.5">${m.pill_time_label || '—'}</div>
            </td>
            <td class="p-2.5 whitespace-nowrap text-right tabular-nums">
                <div class="font-semibold text-xs ${m.today_damage > 0 ? 'text-emerald-400' : 'text-ui-muted'}">
                    ${m.today_damage > 0 ? `+${formatMillions(m.today_damage)}` : '0'}
                </div>
                <div class="text-[10px] text-ui-muted">вчора: ${m.has_yesterday ? formatMillions(m.yesterday_damage) : '—'}</div>
            </td>
            <td class="p-2.5 whitespace-nowrap text-right tabular-nums">
                ${m.build_type === 'ECO'
                    ? `<span class="text-ui-muted">—</span>`
                    : `<div class="font-bold text-xs">~${formatMillions(fishSalvo)}</div>
                       ${m.pill_status === 'ACTIVE' ? `<div class="text-[10px] text-purple-400">в руках ~${formatMillions(getCustomInstantFishSalvo(m))}</div>` : ''}`
                }
            </td>
            <td class="p-2.5 text-right whitespace-nowrap">
                <button type="button" data-user="${encodeURIComponent(m.username)}" onclick="openTargetCalculator(decodeURIComponent(this.dataset.user), 'realtime')" class="ui-btn h-7 px-2.5 rounded-md text-[11px] font-medium">
                    <i class="fa-solid fa-calculator text-[10px]"></i>
                    <span>Калькулятор</span>
                </button>
            </td>
        </tr>
    `;
}

function renderMemberCard(m) {
    const fishSalvo = getCustomFishSalvo(m);
    const isSelected = store.get('selectedFighterIds').has(m.username);
    const pillUi = getPillUiMeta(m);
    const onlineDot = m.hours_offline >= 24 ? 'bg-red-500' : (m.hours_offline >= 3 ? 'bg-amber-400' : 'bg-emerald-400');

    return `
        <article class="ui-card rounded-lg p-3 flex flex-col gap-2.5">
            <!-- Top Row: Checkbox + Avatar + Nick + Lv + Buff Badge -->
            <div class="flex items-start justify-between gap-2">
                <div class="flex items-center gap-2.5 min-w-0">
                    <input type="checkbox" ${isSelected ? 'checked' : ''} data-user="${encodeURIComponent(m.username)}" onchange="toggleMemberSelection(decodeURIComponent(this.dataset.user), this.checked)" class="rounded border-zinc-600 bg-transparent text-emerald-500 focus:ring-0 cursor-pointer shrink-0">
                    <div class="relative shrink-0">
                        <div class="w-9 h-9 rounded-lg bg-ui-muted border border-ui overflow-hidden flex items-center justify-center">
                            ${m.avatar_url ? `<img src="${m.avatar_url}" class="w-full h-full object-cover">` : `<span class="text-xs font-bold">${m.username.charAt(0)}</span>`}
                        </div>
                        <span class="absolute -bottom-0.5 -right-0.5 w-2.5 h-2.5 rounded-full ${onlineDot} border-2 border-[var(--bg-card)]"></span>
                    </div>
                    <div class="min-w-0">
                        <div class="flex items-center gap-1.5">
                            <span class="font-bold text-sm truncate">${m.username}</span>
                            <span class="text-[10px] px-1.5 py-0.5 rounded bg-ui-muted text-ui-secondary tabular-nums shrink-0">Lv.${m.level}</span>
                        </div>
                        <div class="text-[11px] text-ui-muted truncate">${m.build_label} · ${m.last_seen_label}</div>
                    </div>
                </div>
                <span class="inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[10px] border font-medium shrink-0 ${pillUi.cls}">
                    <span class="w-1.5 h-1.5 rounded-full ${pillUi.dot}"></span>
                    <span>${m.pill_time_label || m.pill_label}</span>
                </span>
            </div>

            <!-- Middle Row: Compact HP & Hunger Progress Bars -->
            ${renderProgressBars(m)}

            <!-- Bottom Row: Primary Salvo + Single Calculator Button -->
            <div class="flex items-center justify-between gap-2 pt-2 border-t border-ui">
                <div class="tabular-nums">
                    <div class="text-[10px] text-ui-muted uppercase">Залп 8г · Сьогодні</div>
                    <div class="text-xs font-bold flex items-center gap-2">
                        <span>${m.build_type === 'ECO' ? '—' : `~${formatMillions(fishSalvo)}`}</span>
                        <span class="text-ui-muted font-normal">·</span>
                        <span class="${m.today_damage > 0 ? 'text-emerald-400' : 'text-ui-muted'}">${m.today_damage > 0 ? `+${formatMillions(m.today_damage)}` : '0'}</span>
                    </div>
                </div>
                <button type="button" data-user="${encodeURIComponent(m.username)}" onclick="openTargetCalculator(decodeURIComponent(this.dataset.user), 'realtime')" class="ui-btn h-8 px-3 rounded-md text-xs font-medium shrink-0">
                    <i class="fa-solid fa-calculator text-[11px]"></i>
                    <span>Калькулятор</span>
                </button>
            </div>
        </article>
    `;
}

function renderMembersTable() {
    const tbody = document.getElementById('clanTableBody');
    const cardsContainer = document.getElementById('clanCardsSection');
    if (!tbody || !clanData) return;

    const filtered = getFilteredAndSortedMembers();
    const mode = store.get('viewMode');

    if (filtered.length === 0) {
        const emptyHtml = `<div class="p-8 text-center text-ui-muted text-xs">Бійців не знайдено за вибраними фільтрами.</div>`;
        tbody.innerHTML = `<tr><td colspan="7">${emptyHtml}</td></tr>`;
        if (cardsContainer) cardsContainer.innerHTML = `<div class="col-span-full ui-card rounded-lg">${emptyHtml}</div>`;
        return;
    }

    if (mode === 'cards') {
        if (cardsContainer) cardsContainer.innerHTML = filtered.map(renderMemberCard).join('');
    } else {
        tbody.innerHTML = filtered.map(renderTableRow).join('');
    }
}

// ==================== ЗВІТ (REPORT VIEW) ====================
function renderReportView() {
    if (!clanData || !clanData.members) return;
    const members = clanData.members;

    // 7-day clan damage aggregation
    const dayTotals = [0, 0, 0, 0, 0, 0, 0];
    members.forEach(m => {
        if (Array.isArray(m.history_7d) && m.history_7d.length === 7) {
            m.history_7d.forEach((v, idx) => { dayTotals[idx] += Number(v || 0); });
        }
    });
    // Ensure today's live damage is reflected on the last bar if higher
    const liveToday = Number(clanData.summary?.clan_today_damage || 0);
    if (liveToday > dayTotals[6]) dayTotals[6] = liveToday;

    const maxDay = Math.max(1, ...dayTotals);
    const weeklySum = dayTotals.reduce((a, b) => a + b, 0);

    const elWeekly = document.getElementById('reportWeeklyTotal');
    if (elWeekly) elWeekly.innerText = `Тиждень: ${formatMillions(weeklySum)}`;

    const chartEl = document.getElementById('reportChartContainer');
    const labelsEl = document.getElementById('reportChartLabels');
    if (chartEl && labelsEl) {
        const dayNames = ['-6д', '-5д', '-4д', '-3д', '-2д', 'Вчора', 'Сьогодні'];
        chartEl.innerHTML = dayTotals.map((val, idx) => {
            const pct = Math.max(4, Math.round((val / maxDay) * 100));
            const isToday = idx === 6;
            return `
                <div class="flex-1 flex flex-col items-center justify-end h-full gap-1 group">
                    <span class="text-[10px] tabular-nums font-semibold ${isToday ? 'text-emerald-400' : 'text-ui-secondary'}">${val > 0 ? formatMillions(val) : '0'}</span>
                    <div class="w-full max-w-[42px] rounded-t-md transition-all ${isToday ? 'bg-emerald-500' : 'bg-zinc-600 dark:bg-zinc-700 group-hover:bg-zinc-500'}" style="height:${pct}%"></div>
                </div>
            `;
        }).join('');
        labelsEl.innerHTML = dayNames.map((lbl, idx) => `<span class="${idx === 6 ? 'font-bold text-emerald-400' : ''}">${lbl}</span>`).join('');
    }

    // Top Contributors Leaderboard
    const lbBody = document.getElementById('reportLeaderboardBody');
    if (lbBody) {
        const sorted = [...members]
            .sort((a, b) => (b.weekly_damage || 0) - (a.weekly_damage || 0))
            .slice(0, 20);
        lbBody.innerHTML = sorted.map((m, idx) => `
            <tr class="hover:bg-ui-hover/50">
                <td class="p-2.5 text-center font-bold tabular-nums text-ui-muted">${idx + 1}</td>
                <td class="p-2.5 font-semibold">${m.username} <span class="text-[10px] text-ui-muted font-normal">Lv.${m.level}</span></td>
                <td class="p-2.5 text-ui-secondary">${m.build_label}</td>
                <td class="p-2.5 text-right tabular-nums text-emerald-400 font-semibold">${m.today_damage > 0 ? `+${formatMillions(m.today_damage)}` : '0'}</td>
                <td class="p-2.5 text-right tabular-nums text-ui-secondary">${m.has_yesterday ? formatMillions(m.yesterday_damage) : '—'}</td>
                <td class="p-2.5 text-right tabular-nums font-bold">${formatMillions(m.weekly_damage)}</td>
            </tr>
        `).join('');
    }
}

function copyTelegramReport() {
    if (!clanData) return;
    const mu = clanData.mu;
    const s = clanData.summary;
    const buff = store.get('battleBuff');
    const top = [...clanData.members]
        .sort((a, b) => (b.today_damage || 0) - (a.today_damage || 0))
        .slice(0, 5);

    let md = `⚔️ **WarEra Бойовий Звіт — ${mu.name}**\n`;
    md += `📊 Ліга: **${(mu.weekly_tier || 'Platinum').toUpperCase()}** (#${mu.weekly_rank || '--'})\n`;
    md += `💥 Шкода сьогодні: **+${formatMillions(s.clan_today_damage || 0)}** | Вчора: **${formatMillions(s.clan_yesterday_damage || 0)}**\n`;
    md += `🎯 Готові до залпу (+${buff}%): **${s.pill_ready_count}** ${pluralizeUk(s.pill_ready_count, 'боєць', 'бійці', 'бійців')} | Активні бафи: **${s.pill_active_count}**\n\n`;
    md += `🏆 **Топ за сьогодні:**\n`;
    top.forEach((m, i) => {
        md += `${i + 1}. **${m.username}** — +${formatMillions(m.today_damage || 0)}\n`;
    });

    copyToClipboard(md, 'Звіт (Markdown) скопійовано для Telegram!');
}

// ==================== UNIFIED CALCULATOR SHEET (STRATEGY PATTERN) ====================
let activeCalcMember = null;
let activeCalcMode = 'realtime'; // 'realtime' (CurrentStrategy) | 'theoretical' (PlanStrategy)
let activeCalcTarget = 2000000;
let activeCalcBonus = 84;
let activeCalcWeapon = 'auto';
let activeCalcFood = 'auto';
let activeCalcAmmo = 'auto';
let activeCalcPrestige = 0;
let activeCalcRankBonus = 0;
let activeCalcHealth = 100;
let activeCalcHunger = 10;
let activeIsBuildLocked = false;
let activeCheckEquipped = false;
let activeCalcData = null;
let activeSelectedStrat = null;
let calcRequestSeq = 0;
let calcInputDebounceTimer = null;
let activeCalcAbortController = null;

function updateCalcParamsSummary() {
    const el = document.getElementById('calcParamsSummary');
    if (!el) return;
    const dmgM = activeCalcTarget >= 1000000
        ? `${Number((activeCalcTarget / 1000000).toFixed(1))}M`
        : formatMillions(activeCalcTarget);
    const weaponNames = { auto: 'Авто', sniper: 'Снайперка', tank: 'Танк', rifle: 'Гвинтівка' };
    const wLabel = weaponNames[activeCalcWeapon] || 'Авто';
    el.innerText = `${dmgM} • ${activeCalcBonus}% • ${wLabel}`;
}

function switchCalcMode(mode) {
    if (!Strategies[mode] || activeCalcMode === mode) return;
    activeCalcMode = mode;
    activeCalcData = null;
    activeSelectedStrat = null;
    activeIsBuildLocked = mode === 'realtime' && activeCalcMember && !!activeCalcMember.is_build_locked && !!activeCalcMember.saved_build;

    // Clear stale Plan/Current DOM immediately so old items/footer never linger
    const shopBody = document.getElementById('calcShoppingTableBody');
    if (shopBody) shopBody.innerHTML = `<tr><td colspan="4" class="p-3 text-center text-ui-muted">Оновлення списку покупок...</td></tr>`;
    const stratBody = document.getElementById('calcStrategiesBody');
    if (stratBody) stratBody.innerHTML = '';
    const banner = document.getElementById('calcStatusBanner');
    if (banner) banner.innerHTML = '';

    applyCalcStrategyUI();
    fetchCalculatorPlan(false);
}

function applyCalcStrategyUI() {
    const strat = Strategies[activeCalcMode] || Strategies.realtime;
    const btnRT = document.getElementById('calcModeBtn_realtime');
    const btnTH = document.getElementById('calcModeBtn_theoretical');
    if (btnRT) {
        btnRT.className = activeCalcMode === 'realtime'
            ? 'px-2.5 py-1 rounded-md font-semibold transition-colors bg-ui-muted text-ui-primary'
            : 'px-2.5 py-1 rounded-md font-medium transition-colors text-ui-muted hover:text-ui-primary';
    }
    if (btnTH) {
        btnTH.className = activeCalcMode === 'theoretical'
            ? 'px-2.5 py-1 rounded-md font-semibold transition-colors bg-purple-500/20 text-purple-400'
            : 'px-2.5 py-1 rounded-md font-medium transition-colors text-ui-muted hover:text-ui-primary';
    }

    const simBox = document.getElementById('calcTheoreticalResourcesBox');
    if (simBox) simBox.classList.toggle('hidden', !strat.showSimInputs);

    const banner = document.getElementById('calcStatusBanner');
    if (banner) banner.classList.toggle('hidden', activeCalcMode === 'realtime');

    const btnSave = document.getElementById('btnSaveTarget');
    const btnClose = document.getElementById('btnCloseTheoretical');
    if (btnSave) btnSave.classList.toggle('hidden', !strat.canSave);
    if (btnClose) btnClose.classList.toggle('hidden', strat.canSave);
}

function openTargetCalculator(username, mode = 'realtime') {
    if (!clanData || !clanData.members) return;
    const m = clanData.members.find(x => x.username === username);
    if (!m) return;

    activeCalcMember = m;
    activeCalcMode = Strategies[mode] ? mode : 'realtime';
    activeCheckEquipped = false;
    activeIsBuildLocked = activeCalcMode === 'realtime' && !!m.is_build_locked && !!m.saved_build;

    const modal = document.getElementById('targetCalcModal');
    if (modal) modal.classList.remove('hidden');

    document.getElementById('calcUserName').innerText = m.username;
    document.getElementById('calcUserAvatar').src = m.avatar_url || 'https://media.warera.io/images/itemsv2/sniper.png';
    document.getElementById('calcUserLevel').innerText = `Lv.${m.level || 0}`;
    document.getElementById('calcUserRank').innerText = `Ранг ${m.military_rank || 0}`;
    document.getElementById('calcPrestigeBadge').innerText = `MP ${m.mastery_points ?? m.prestige ?? 0}`;
    document.getElementById('calcPillBadge').innerText = m.pill_label || 'Готовий';
    document.getElementById('calcHealthBadge').innerText = `HP: ${Math.round(m.health_curr ?? 0)}/${Math.round(m.health_max ?? 0)}`;
    document.getElementById('calcHungerBadge').innerText = `Голод: ${Number((m.hunger_curr ?? 0).toFixed(1))}/${Number((m.hunger_max ?? 0).toFixed(1))}`;

    activeCalcTarget = m.target_damage || 2000000;
    activeCalcBonus = m.target_battle_bonus ?? store.get('battleBuff') ?? 84;
    activeCalcWeapon = m.target_weapon || 'auto';
    activeCalcFood = m.target_food || 'auto';
    activeCalcAmmo = m.target_ammo || 'auto';
    activeCalcPrestige = m.target_prestige ?? m.mastery_points ?? m.prestige ?? 0;
    const serverRankBonus = m.rank_bonus_pct ?? m.military_rank_bonus_pct ?? 0;
    activeCalcRankBonus = (m.target_rank_bonus != null && m.target_rank_bonus > 0) ? m.target_rank_bonus : serverRankBonus;
    activeCalcHealth = Math.round(m.health_max || m.health_curr || 100);
    activeCalcHunger = Number((m.hunger_max || m.hunger_curr || 10).toFixed(1));

    document.getElementById('calcTargetInput').value = (activeCalcTarget / 1000000).toString();
    document.getElementById('calcBonusInput').value = activeCalcBonus;
    document.getElementById('calcPrestigeInput').value = activeCalcPrestige;
    document.getElementById('calcRankBonusInput').value = activeCalcRankBonus;
    document.getElementById('calcHealthInput').value = activeCalcHealth;
    document.getElementById('calcHungerInput').value = activeCalcHunger;

    updateCalcTargetHint(activeCalcTarget);
    updateBonusPresetButtonsUI();
    updateWeaponSelectorUI();
    updateFoodSelectorUI();
    updateAmmoSelectorUI();
    updateCalcParamsSummary();
    const paramsDetails = document.getElementById('calcParamsDetails');
    if (paramsDetails) paramsDetails.open = window.innerWidth >= 768;
    initArmorCalcWidget(m);
    applyCalcStrategyUI();
    fetchCalculatorPlan(false);
}

function closeTargetCalculator() {
    const modal = document.getElementById('targetCalcModal');
    if (modal) modal.classList.add('hidden');
}

function onCalcHealthInput(val) {
    const n = parseFloat(val);
    activeCalcHealth = isNaN(n) ? 0 : Math.max(0, n);
    scheduleCalcFetch();
}

function onCalcHungerInput(val) {
    const n = parseFloat(val);
    activeCalcHunger = isNaN(n) ? 0 : Math.max(0, n);
    scheduleCalcFetch();
}

function setCalcMaxHealth() {
    if (!activeCalcMember) return;
    activeCalcHealth = Math.round(activeCalcMember.health_max || 100);
    document.getElementById('calcHealthInput').value = activeCalcHealth;
    fetchCalculatorPlan(false);
}

function setCalcMaxHunger() {
    if (!activeCalcMember) return;
    activeCalcHunger = Number((activeCalcMember.hunger_max || 10).toFixed(1));
    document.getElementById('calcHungerInput').value = activeCalcHunger;
    fetchCalculatorPlan(false);
}

function updateCalcTargetHint(rawDmg) {
    const el = document.getElementById('calcTargetHint');
    if (el) el.innerText = `= ${formatNumber(rawDmg)} шкоди`;
}

function scheduleCalcFetch() {
    clearTimeout(calcInputDebounceTimer);
    calcInputDebounceTimer = setTimeout(() => fetchCalculatorPlan(false), 320);
}

function onCalcTargetInput(val) {
    const parsed = parseFloat(String(val).replace(',', '.'));
    if (!isNaN(parsed) && parsed > 0) {
        activeCalcTarget = Math.round(parsed * 1000000);
        updateCalcTargetHint(activeCalcTarget);
        updateCalcParamsSummary();
        scheduleCalcFetch();
    }
}

function setCalcTarget(valInMillions) {
    activeCalcTarget = Math.round(valInMillions * 1000000);
    document.getElementById('calcTargetInput').value = valInMillions;
    updateCalcTargetHint(activeCalcTarget);
    updateCalcParamsSummary();
    fetchCalculatorPlan(false);
}

function updateBonusPresetButtonsUI() {
    [50, 65, 80, 100].forEach(val => {
        const btn = document.getElementById(`bonusPresetBtn_${val}`);
        if (btn) btn.classList.toggle('active', Math.abs(activeCalcBonus - val) < 0.01);
    });
}

function onCalcBonusInput(val) {
    const parsed = parseFloat(val);
    activeCalcBonus = isNaN(parsed) ? 0 : Math.max(0, parsed);
    updateBonusPresetButtonsUI();
    updateCalcParamsSummary();
    scheduleCalcFetch();
}

function setCalcBonus(val) {
    activeCalcBonus = val;
    document.getElementById('calcBonusInput').value = val;
    updateBonusPresetButtonsUI();
    updateCalcParamsSummary();
    fetchCalculatorPlan(false);
}

function onCalcPrestigeInput(val) {
    const parsed = parseInt(val, 10);
    activeCalcPrestige = isNaN(parsed) ? 0 : Math.max(0, Math.min(20, parsed));
    scheduleCalcFetch();
}

function onCalcRankBonusInput(val) {
    const parsed = parseFloat(val);
    activeCalcRankBonus = isNaN(parsed) ? 0 : Math.max(0, parsed);
    scheduleCalcFetch();
}

function setCalcWeapon(w) { activeCalcWeapon = w; updateWeaponSelectorUI(); updateCalcParamsSummary(); fetchCalculatorPlan(false); }
function updateWeaponSelectorUI() {
    ['auto', 'sniper', 'tank', 'rifle'].forEach(k => {
        const b = document.getElementById(`weaponBtn_${k}`);
        if (b) b.classList.toggle('active', activeCalcWeapon === k);
    });
}

function setCalcFood(f) { activeCalcFood = f; updateFoodSelectorUI(); fetchCalculatorPlan(false); }
function updateFoodSelectorUI() {
    ['auto', 'steak', 'cookedFish'].forEach(k => {
        const b = document.getElementById(`foodBtn_${k}`);
        if (b) b.classList.toggle('active', activeCalcFood === k);
    });
}

function setCalcAmmo(a) { activeCalcAmmo = a; updateAmmoSelectorUI(); fetchCalculatorPlan(false); }
function updateAmmoSelectorUI() {
    ['auto', 'lightAmmo', 'ammo', 'heavyAmmo'].forEach(k => {
        const b = document.getElementById(`ammoBtn_${k}`);
        if (b) b.classList.toggle('active', activeCalcAmmo === k);
    });
}

function toggleCheckEquippedSet() {
    activeCheckEquipped = !activeCheckEquipped;
    const btn = document.getElementById('btnCheckEquippedHeader');
    if (btn) btn.classList.toggle('ui-btn-primary', activeCheckEquipped);
    fetchCalculatorPlan(false);
}

function initArmorCalcWidget(m) {
    const chestEl = document.getElementById('armorCalcChest');
    const pantsEl = document.getElementById('armorCalcPants');
    const skillEl = document.getElementById('armorCalcSkillArmor');
    if (!chestEl || !pantsEl || !skillEl) return;
    // Read actual skill/equipment armor values from clan_analyzer payload (not non-existent armor_chest/pants/skill)
    const armorSk = (m && m.skills && m.skills.armor) || {};
    const eqArmor = Number(armorSk.equipment || m.equipped_armor || 0);
    chestEl.value = Math.round(eqArmor / 2);
    pantsEl.value = Math.round(eqArmor - Math.round(eqArmor / 2));
    skillEl.value = Number(armorSk.value || 0);
    recalcArmorHpWidget();
}

function recalcArmorHpWidget() {
    const c = parseFloat(document.getElementById('armorCalcChest')?.value || '0') || 0;
    const p = parseFloat(document.getElementById('armorCalcPants')?.value || '0') || 0;
    const s = parseFloat(document.getElementById('armorCalcSkillArmor')?.value || '0') || 0;
    const totalArmor = Math.max(0, c + p + s);
    // Match backend SSOT (combat_constants.py): ARMOR_SOFTCAP_K = 32, MIN_HP_COST_PER_HIT = 0.50
    const ARMOR_SOFTCAP_K = 32.0;
    const armorRed = totalArmor > 0 ? (totalArmor / (totalArmor + ARMOR_SOFTCAP_K)) : 0.0;
    const hpPerHit = Math.max(0.5, 10.0 * (1.0 - armorRed));
    const resArmor = document.getElementById('armorCalcResArmor');
    const resHp = document.getElementById('armorCalcResHp');
    const sumHp = document.getElementById('armorCalcSummaryHp');
    if (resArmor) resArmor.innerText = `${Math.round(totalArmor)} · ${(armorRed * 100).toFixed(1)}%`;
    if (resHp) resHp.innerText = `${hpPerHit.toFixed(2)} HP/уд.`;
    if (sumHp) sumHp.innerText = `${hpPerHit.toFixed(2)} HP/уд.`;
}

async function fetchCalculatorPlan(forceUnlock = false) {
    if (!activeCalcMember) return;
    if (activeCalcAbortController) {
        try { activeCalcAbortController.abort(); } catch (e) {}
    }
    activeCalcAbortController = new AbortController();
    const reqId = ++calcRequestSeq;
    const strategy = Strategies[activeCalcMode] || Strategies.realtime;
    const optimalCard = document.getElementById('calcOptimalCard');

    if (optimalCard) {
        optimalCard.innerHTML = `
            <div class="flex items-center gap-2 text-xs text-ui-secondary py-1">
                <i class="fa-solid fa-spinner fa-spin"></i>
                <span>Розрахунок оптимального білду (${strategy.label})...</span>
            </div>
        `;
    }

    try {
        const basePath = window.location.pathname.replace(/\/(clan(\.html)?|index\.html)?\/?$/, '');
        const extraParams = strategy.buildQueryParams({
            checkEquipped: activeCheckEquipped,
            forceUnlock,
            isBuildLocked: activeIsBuildLocked,
            health: activeCalcHealth,
            hunger: activeCalcHunger
        });
        const url = `${basePath ? `${basePath}/` : '/'}api/calculator?nick=${encodeURIComponent(activeCalcMember.username)}&target=${activeCalcTarget}&ammo=${activeCalcAmmo}&food=${activeCalcFood}&bonus=${activeCalcBonus}&mastery=${activeCalcPrestige}&prestige=${activeCalcPrestige}&rank_bonus=${activeCalcRankBonus}&weapon=${activeCalcWeapon}${extraParams}`;

        const resp = await fetch(url, { signal: activeCalcAbortController.signal });
        if (reqId !== calcRequestSeq) return;
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const data = await resp.json();
        if (reqId !== calcRequestSeq) return;
        if (data.status !== 'ok' || !data.result) throw new Error(data.message || 'Помилка калькулятора');

        activeCalcData = data.result;
        activeIsBuildLocked = (!strategy.autoLock || activeCheckEquipped) ? false : !!activeCalcData.is_build_locked;
        activeSelectedStrat = activeCalcData.best_strategy;
        renderCalculatorUI(activeCalcData);

        if (strategy.autoLock && !activeCheckEquipped && !activeIsBuildLocked && activeSelectedStrat) {
            saveCurrentTarget(false, true).catch(() => {});
        }
    } catch (err) {
        if (err && err.name === 'AbortError') return;
        console.error('Calculator fetch error:', err);
        if (optimalCard) {
            optimalCard.innerHTML = `<div class="text-xs text-red-400 py-1"><i class="fa-solid fa-triangle-exclamation mr-1"></i> ${err.message}</div>`;
        }
    }
}

function renderCalculatorUI(result) {
    const p = result.player;
    const t = result.target;
    const best = result.best_strategy;
    const strategy = Strategies[activeCalcMode] || Strategies.realtime;
    const strat = activeSelectedStrat || best;

    const timeSpan = document.getElementById('calcUpdatedTime');
    if (timeSpan && result.updated_at) {
        timeSpan.innerText = `оновлено ${new Date(result.updated_at).toLocaleTimeString()}`;
    }

    const banner = document.getElementById('calcStatusBanner');
    if (banner) {
        const statusSummary = strategy.formatStatusSummary(p, t, strat);
        banner.innerHTML = `<div>${statusSummary.left}</div><div>${statusSummary.right}</div>`;
    }

    // Sticky Result Banner
    const optimalCard = document.getElementById('calcOptimalCard');
    if (optimalCard && strat) {
        const isReachable = !!strat.can_reach_in_session;
        const reachBadge = isReachable
            ? `<span class="px-2 py-0.5 rounded-full bg-emerald-500/10 text-emerald-400 border border-emerald-500/25 text-[10px] font-semibold">Досяжно</span>`
            : `<span class="px-2 py-0.5 rounded-full bg-red-500/10 text-red-400 border border-red-500/25 text-[10px] font-semibold">Ліміт голоду</span>`;

        const profitText = strat.net_profit >= 0
            ? `<span class="whitespace-nowrap text-emerald-400">+${formatNumber(strat.net_profit)} Coins профіт</span>`
            : `<span class="whitespace-nowrap text-amber-400">-${formatNumber(Math.abs(strat.net_profit))} Coins чисті витрати</span>`;

        const maxDmgVal = Number(strat.max_possible_damage || 0);
        const maxHitsVal = Number(strat.max_possible_hits || 0);
        const ceilingHtml = maxDmgVal > 0
            ? `<span class="whitespace-nowrap text-sky-400 font-medium">Стеля: ${formatMillions(maxDmgVal)} (${formatNumber(maxHitsVal)} уд.)</span>`
            : '';

        optimalCard.innerHTML = `
            <div class="flex items-center justify-between gap-2.5 sm:gap-3">
                <div class="min-w-0">
                    <div class="flex items-center gap-2 flex-wrap">
                        <span class="font-bold text-sm truncate">${strat.label}</span>
                        ${reachBadge}
                    </div>
                    <div class="text-[11px] text-ui-secondary tabular-nums mt-0.5 flex items-center gap-x-2 gap-y-0.5 flex-wrap">
                        <span class="whitespace-nowrap">${strat.food_name} · ${formatNumber(strat.hits_needed)} уд.</span>
                        ${ceilingHtml ? `<span class="text-ui-muted">·</span>${ceilingHtml}` : ''}
                        <span class="text-ui-muted">·</span>
                        ${profitText}
                    </div>
                </div>
                <div class="text-right shrink-0 tabular-nums">
                    <div class="text-[10px] text-ui-muted uppercase">Бюджет</div>
                    <div class="text-base sm:text-lg font-extrabold text-emerald-400">${formatNumber(strat.grand_total_cost)} <span class="text-xs font-semibold">Coins</span></div>
                </div>
            </div>
        `;
    }

    // Compact Shopping List Table
    renderShoppingList(strat);

    // Alternative Strategies Table
    const tbody = document.getElementById('calcStrategiesBody');
    if (tbody && Array.isArray(result.strategies)) {
        tbody.innerHTML = result.strategies.map(s => {
            const isSel = strat && strat.strategy_key === s.strategy_key;
            return `
                <tr onclick="selectStrategyRow('${s.strategy_key}')" class="cursor-pointer transition-colors ${isSel ? 'bg-ui-muted font-semibold' : 'hover:bg-ui-hover/60'}">
                    <td class="p-2 font-sans">${s.label} <span class="text-[10px] text-ui-muted">(${s.food_name})</span></td>
                    <td class="p-2 text-center">${s.ammo_badge}</td>
                    <td class="p-2 text-center">${formatNumber(s.hits_needed)}</td>
                    <td class="p-2 text-center">${s.weapons_burned} шт</td>
                    <td class="p-2 text-center">${s.armor_sets_burned}</td>
                    <td class="p-2 text-center">${s.food_units_needed}</td>
                    <td class="p-2 text-right font-bold ${s.is_best_value ? 'text-emerald-400' : ''}">${formatNumber(s.grand_total_cost)}</td>
                    <td class="p-2 text-center">${s.can_reach_in_session ? '<span class="text-emerald-400">✓</span>' : '<span class="text-red-400">✕</span>'}</td>
                </tr>
            `;
        }).join('');
    }
}

function selectStrategyRow(stratKey) {
    if (!activeCalcData || !activeCalcData.strategies) return;
    const found = activeCalcData.strategies.find(s => s.strategy_key === stratKey);
    if (!found) return;
    activeSelectedStrat = found;
    renderCalculatorUI(activeCalcData);
}

const TIER_STYLES = {
    1: {
        wrapper: 'border-zinc-300 dark:border-zinc-700 bg-zinc-100 dark:bg-zinc-800/80',
        badge: 'border-zinc-300 dark:border-zinc-700 bg-zinc-100 dark:bg-zinc-800/80 text-zinc-600 dark:text-zinc-300'
    },
    2: {
        wrapper: 'border-emerald-500/50 bg-emerald-500/15',
        badge: 'border-emerald-500/50 bg-emerald-500/15 text-emerald-600 dark:text-emerald-400'
    },
    3: {
        wrapper: 'border-sky-500/50 bg-sky-500/15',
        badge: 'border-sky-500/50 bg-sky-500/15 text-sky-600 dark:text-sky-400'
    },
    4: {
        wrapper: 'border-purple-500/50 bg-purple-500/15',
        badge: 'border-purple-500/50 bg-purple-500/15 text-purple-600 dark:text-purple-400'
    },
    5: {
        wrapper: 'border-amber-500/50 bg-amber-500/15',
        badge: 'border-amber-500/50 bg-amber-500/15 text-amber-600 dark:text-amber-400'
    },
    6: {
        wrapper: 'border-red-500/50 bg-red-500/15',
        badge: 'border-red-500/50 bg-red-500/15 text-red-600 dark:text-red-400'
    }
};

function getItemTierStyle(item) {
    const code = (item.item_code || '').toLowerCase();
    const name = (item.name || '').toLowerCase();
    const rarity = (item.rarity || '').toLowerCase();
    const slot = (item.slot || '').toLowerCase();

    let tierNum = Number(item.tier) || 0;
    if (!tierNum) {
        if (rarity === 'mythic') tierNum = 6;
        else if (rarity === 'legendary') tierNum = 5;
        else if (rarity === 'epic') tierNum = 4;
        else if (rarity === 'rare') tierNum = 3;
        else if (rarity === 'uncommon') tierNum = 2;
        else if (rarity === 'common') tierNum = 1;
    }

    if (!tierNum && (slot === 'ammo' || code.includes('ammo') || name.includes('набої'))) {
        if (code === 'heavyammo' || name.includes('+40') || name.includes('фіолет')) tierNum = 4;
        else if (code === 'ammo' || name.includes('+20') || name.includes('син')) tierNum = 3;
        else if (code === 'lightammo' || name.includes('+10') || name.includes('зелен')) tierNum = 2;
        else tierNum = 1;
    }

    if (!tierNum && (slot === 'food' || code === 'steak' || code === 'cookedfish' || code === 'fish')) {
        if (code === 'cookedfish' || code === 'fish' || name.includes('риб')) tierNum = 4;
        else if (code === 'steak' || name.includes('стейк')) tierNum = 3;
        else tierNum = 1;
    }

    return TIER_STYLES[tierNum] || TIER_STYLES[1];
}

function renderShoppingList(strat) {
    const tbody = document.getElementById('calcShoppingTableBody');
    if (!tbody || !strat) return;
    const slots = strat.build_slots || [];
    if (slots.length === 0) {
        tbody.innerHTML = `<tr><td colspan="4" class="p-4 text-center text-ui-secondary">Додаткові покупки не потрібні (0 Coins).</td></tr>`;
        return;
    }
    tbody.innerHTML = slots.map(item => {
        const cleanName = (item.name || '').replace(/\s*\([^)]*\)\s*$/, '').trim();
        const tier = item.tier ? `T${item.tier}` : '';
        const tierStyle = getItemTierStyle(item);
        const qty = item.qty_needed ?? item.qty_required_total ?? item.qty ?? item.units ?? 0;
        const rawPrice = item.total_price ?? item.total_cost ?? item.price ?? 0;
        const price = item.already_equipped ? 'Надіто' : `${formatNumber(rawPrice)} Coins`;
        const statsText = (item.target_stats || '—')
            .replace(/Крит\.?\s*-?\s*урон/gi, 'Крит. шкода')
            .replace(/урон/gi, 'шкода');
        const fallbackSrc = item.slot === 'food'
            ? 'https://media.warera.io/images/itemsv2/steak.png'
            : (item.slot === 'ammo'
                ? 'https://media.warera.io/images/itemsv2/lightAmmo.png'
                : 'https://media.warera.io/images/itemsv2/sniper.png');
        const imgSrc = item.image_url || fallbackSrc;

        return `
            <tr class="hover:bg-ui-hover/50">
                <td class="p-2 font-medium">
                    <div class="flex items-center gap-2 min-w-0">
                        <div class="w-7 h-7 sm:w-8 sm:h-8 rounded-md border ${tierStyle.wrapper} p-0.5 shrink-0 flex items-center justify-center">
                            <img src="${imgSrc}" alt="${cleanName}" class="w-full h-full object-contain" onerror="this.onerror=null; this.src='${fallbackSrc}';">
                        </div>
                        <div class="min-w-0 flex items-center gap-1 flex-wrap">
                            <span class="truncate">${cleanName}</span>
                            ${tier ? `<span class="px-1 py-0.5 rounded border ${tierStyle.badge} text-[10px] font-semibold tabular-nums shrink-0">${tier}</span>` : ''}
                        </div>
                    </div>
                </td>
                <td class="p-2 text-ui-secondary text-[11px]">${statsText}</td>
                <td class="p-2 text-center tabular-nums whitespace-nowrap">${qty}</td>
                <td class="p-2 text-right tabular-nums whitespace-nowrap font-semibold ${item.already_equipped ? 'text-emerald-400' : ''}">${price}</td>
            </tr>
        `;
    }).join('');
}

async function saveCurrentTarget(andClose = true, silent = false) {
    if (!activeCalcMember) return;
    const btn = document.getElementById('btnSaveTarget');
    if (btn && !silent) btn.innerHTML = `<i class="fa-solid fa-spinner fa-spin"></i> Збереження...`;

    try {
        const basePath = window.location.pathname.replace(/\/(clan(\.html)?|index\.html)?\/?$/, '');
        const postUrl = `${basePath ? `${basePath}/` : '/'}api/clan/targets`;
        const stratToSave = activeSelectedStrat || (activeCalcData && activeCalcData.best_strategy);
        let savedBuildPayload = null;
        if (stratToSave) {
            savedBuildPayload = Object.assign({}, stratToSave);
            if (!savedBuildPayload.initial_target_damage) {
                savedBuildPayload.initial_target_damage = activeCalcTarget;
                savedBuildPayload.initial_today_damage = Number(activeCalcMember.today_damage || 0);
                savedBuildPayload.initial_grand_total = stratToSave.grand_total_cost;
                savedBuildPayload.initial_hits = stratToSave.hits_needed;
            }
        }

        const postHeaders = { 'Content-Type': 'application/json' };
        try {
            const savedToken = localStorage.getItem('warera_dashboard_token');
            if (savedToken) postHeaders['X-Dashboard-Token'] = savedToken;
        } catch (e) {}

        const resp = await fetch(postUrl, {
            method: 'POST',
            headers: postHeaders,
            body: JSON.stringify({
                username: activeCalcMember.username,
                user_id: activeCalcMember.user_id || '',
                target_damage: activeCalcTarget,
                gear_tier: stratToSave ? (stratToSave.tier_name || `t${stratToSave.tier_num || 5}`) : 'epic',
                use_pill: true,
                use_fish: stratToSave ? stratToSave.food_key === 'cookedFish' : true,
                battle_bonus: activeCalcBonus,
                weapon: activeCalcWeapon,
                food: activeCalcFood,
                ammo: activeCalcAmmo,
                mastery: activeCalcPrestige,
                prestige: activeCalcPrestige,
                rank_bonus: activeCalcRankBonus,
                saved_strategy_key: stratToSave ? stratToSave.strategy_key : null,
                saved_strategy_label: stratToSave ? stratToSave.label : null,
                saved_build: savedBuildPayload,
                is_build_locked: true
            })
        });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const data = await resp.json();
        if (data.status !== 'ok') throw new Error(data.message || 'Помилка збереження');

        activeCalcMember.target_damage = activeCalcTarget;
        activeCalcMember.saved_build = savedBuildPayload;
        activeCalcMember.is_build_locked = true;
        activeIsBuildLocked = true;

        renderMembersTable();
        if (!silent) showToast(`Ціль ${formatMillions(activeCalcTarget)} збережено!`);
        if (andClose) closeTargetCalculator();
    } catch (err) {
        console.error('Save target error:', err);
        if (!silent) showToast(`Помилка: ${err.message}`, false);
    } finally {
        if (btn) btn.innerHTML = `<i class="fa-solid fa-floppy-disk"></i><span>Зберегти ціль і закрити</span>`;
    }
}

async function unlockCurrentBuild() {
    activeIsBuildLocked = false;
    await fetchCalculatorPlan(true);
}

// ==================== INIT ====================
document.addEventListener('DOMContentLoaded', () => {
    applyClanViewUI(store.get('activeTab'));
    updateFilterChipsUI();
    updateSortControls();
    updateViewModeUI();
    loadClanData(false);
});
