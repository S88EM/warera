/**
 * WarEra — Снайпер Битв (Purple Sniper)
 * Refactored for shadcn/ui Zinc Design System + Smart Empty State.
 */
let allBattles = [];
let autoRefreshTimer = null;

function setFilterSniperOnly() {
    const el = document.getElementById('timingFilter');
    if (el) el.value = 'sniper';
    applyFilters();
}

function expandDmgTo100k() {
    const dmgEl = document.getElementById('dmgFilter');
    if (dmgEl) dmgEl.value = '100000';
    applyFilters();
}

function resetSniperFilters() {
    const s = document.getElementById('searchInput');
    const t = document.getElementById('timingFilter');
    const d = document.getElementById('dmgFilter');
    const ty = document.getElementById('typeFilter');
    const b = document.getElementById('bountyFilter');
    if (s) s.value = '';
    if (t) t.value = 'all';
    if (d) d.value = 'all';
    if (ty) ty.value = 'all';
    if (b) b.value = 'all';
    applyFilters();
}

async function fetchData(manual = false) {
    const icon = document.getElementById('refreshIcon');
    if (icon) icon.classList.add('fa-spin');

    try {
        const basePath = window.location.pathname.replace(/\/(battles(\.html)?|sniper(\.html)?|index\.html)?\/?$/, '');
        const apiUrl = basePath ? `${basePath}/api/battles` : '/api/battles';
        const res = await fetch(apiUrl);
        if (!res.ok) throw new Error('Помилка сервера: ' + res.status);
        allBattles = await res.json();
        renderKPIs();
        applyFilters();
        if (manual) showToast('Дані битв успішно оновлено!');
    } catch (err) {
        console.error(err);
        if (manual) showToast('Не вдалося завантажити дані: ' + err.message, false);
    } finally {
        if (icon) icon.classList.remove('fa-spin');
    }
}

function renderKPIs() {
    document.getElementById('statTotalBattles').textContent = allBattles.length;
    const purpleBattles = allBattles.filter(b => b.roundCutoff.has_purple || b.battleCutoff.has_purple);
    document.getElementById('statPurpleBattles').textContent = purpleBattles.length;

    let lowestDmg = Infinity;
    let lowestLoc = 'Немає активних';
    let sniperCount = 0;

    allBattles.forEach(b => {
        if (b.timing && b.timing.isSniperWindow) sniperCount++;
        if (b.bestPurpleMinDamage !== null && b.bestPurpleMinDamage < lowestDmg) {
            lowestDmg = b.bestPurpleMinDamage;
            lowestLoc = `${b.region.name} (${formatDmg(lowestDmg)})`;
        }
    });

    document.getElementById('statSniperCount').textContent = sniperCount;

    const banner = document.getElementById('sniperAlertBanner');
    if (sniperCount > 0) {
        document.getElementById('sniperAlertCount').textContent = sniperCount;
        banner.classList.remove('hidden');
    } else {
        banner.classList.add('hidden');
    }

    if (lowestDmg !== Infinity) {
        document.getElementById('statMinPurpleDmg').textContent = formatDmg(lowestDmg);
        document.getElementById('statMinPurpleLoc').textContent = lowestLoc;
    } else {
        document.getElementById('statMinPurpleDmg').textContent = '—';
        document.getElementById('statMinPurpleLoc').textContent = 'Немає фіолу';
    }
}

function applyFilters() {
    const search = (document.getElementById('searchInput')?.value || '').toLowerCase().trim();
    const dmgFilter = document.getElementById('dmgFilter')?.value || '75000';
    const typeFilter = document.getElementById('typeFilter')?.value || 'all';
    const timingFilter = document.getElementById('timingFilter')?.value || 'all';
    const bountyFilter = document.getElementById('bountyFilter')?.value || 'all';

    if (window.WarEraStore) {
        window.WarEraStore.setState({
            sniperFilters: { search, timing: timingFilter, dmg: dmgFilter, type: typeFilter, bounty: bountyFilter }
        });
    }

    const filtered = allBattles.filter(b => {
        if (search) {
            const matchReg = b.region.name.toLowerCase().includes(search);
            const matchAtt = b.attacker.name.toLowerCase().includes(search);
            const matchDef = b.defender.name.toLowerCase().includes(search);
            if (!matchReg && !matchAtt && !matchDef) return false;
        }
        if (bountyFilter === 'bounties_only' && !b.hasBounty) return false;
        if (typeFilter !== 'all' && b.type !== typeFilter) return false;
        if (timingFilter === 'sniper' && (!b.timing || !b.timing.isSniperWindow)) return false;
        if (timingFilter === 'closing_soon' && (!b.timing || b.timing.minutesLeft > 35)) return false;

        if (dmgFilter === 'purple_only') {
            if (!b.roundCutoff.has_purple && !b.battleCutoff.has_purple) return false;
        } else if (dmgFilter !== 'all') {
            const maxAllowed = parseInt(dmgFilter, 10);
            if (b.bestPurpleMinDamage === null || b.bestPurpleMinDamage > maxAllowed) return false;
        }
        return true;
    });

    document.getElementById('filteredCount').textContent = `Показано ${filtered.length} з ${allBattles.length} битв`;
    renderBattlesList(filtered, dmgFilter);
}

function renderBattlesList(battles, activeDmgFilter) {
    const container = document.getElementById('battlesContainer');
    if (!battles.length) {
        // Check if active sniper-window battles are hidden by a strict damage filter
        const hiddenSniperBattles = allBattles.filter(b => b.timing && b.timing.isSniperWindow && b.bestPurpleMinDamage !== null);
        const hiddenUnder100k = hiddenSniperBattles.filter(b => b.bestPurpleMinDamage <= 100000);
        const showExpandBtn = activeDmgFilter === '75000' && hiddenUnder100k.length > 0;
        const exampleHint = hiddenSniperBattles.length > 0
            ? `Виявлено <b>${hiddenSniperBattles.length}</b> битв у снайперському вікні (від <b>${formatDmg(Math.min(...hiddenSniperBattles.map(x => x.bestPurpleMinDamage)))}</b> dmg), прихованих поточним порогом.`
            : 'Жодна битва не відповідає вибраним фільтрам.';

        container.innerHTML = `
            <div class="ui-card rounded-lg p-8 text-center space-y-3">
                <div class="w-10 h-10 rounded-full bg-ui-muted mx-auto flex items-center justify-center text-ui-muted">
                    <i class="fa-solid fa-filter-circle-xmark text-base"></i>
                </div>
                <div class="space-y-1">
                    <p class="text-sm font-semibold">Битви не знайдено</p>
                    <p class="text-xs text-ui-secondary max-w-md mx-auto">${exampleHint}</p>
                </div>
                <div class="flex items-center justify-center gap-2 flex-wrap pt-1">
                    ${showExpandBtn ? `
                        <button type="button" onclick="expandDmgTo100k()" class="ui-btn-primary h-8 px-3 rounded-md text-xs">
                            Розширити поріг до 100k
                        </button>
                    ` : ''}
                    <button type="button" onclick="resetSniperFilters()" class="ui-btn h-8 px-3 rounded-md text-xs">
                        Скинути фільтри
                    </button>
                </div>
            </div>
        `;
        return;
    }

    container.innerHTML = battles.map(b => {
        const rc = b.roundCutoff;
        const bc = b.battleCutoff;
        const tm = b.timing || {};

        let typeBadge = '<span class="px-2 py-0.5 rounded bg-ui-muted text-ui-secondary text-[10px] font-medium">Повстання</span>';
        if (b.type === 'war') typeBadge = '<span class="px-2 py-0.5 rounded bg-red-500/10 text-red-400 border border-red-500/20 text-[10px] font-medium">Війна</span>';
        else if (b.type === 'tournament') typeBadge = '<span class="px-2 py-0.5 rounded bg-purple-500/10 text-purple-400 border border-purple-500/20 text-[10px] font-medium">Турнір</span>';

        const bountyBadge = b.hasBounty
            ? `<span class="px-2 py-0.5 rounded bg-amber-500/10 text-amber-400 border border-amber-500/25 text-[10px] font-semibold tabular-nums">Баунті ${b.maxBountyRate}/1k</span>`
            : '';

        let timeBadge = `<span class="px-2 py-0.5 rounded bg-ui-muted text-ui-secondary text-[11px] tabular-nums">${tm.formattedEta || '—'}</span>`;
        if (tm.isSniperWindow) {
            timeBadge = `<span class="px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-400 border border-emerald-500/30 text-[11px] font-semibold tabular-nums">Вікно: ${tm.formattedEta}</span>`;
        } else if (tm.status === 'urgent') {
            timeBadge = `<span class="px-2 py-0.5 rounded bg-amber-500/15 text-amber-400 border border-amber-500/30 text-[11px] font-semibold tabular-nums">Фінал: ${tm.formattedEta}</span>`;
        }

        const attPts = b.attacker.roundPoints;
        const defPts = b.defender.roundPoints;
        const maxPts = b.round.pointsToWin || 300;
        const attPercent = Math.min(100, Math.round((attPts / maxPts) * 100));
        const defPercent = Math.min(100, Math.round((defPts / maxPts) * 100));

        const roundBlock = rc.has_purple ? `
            <div class="ui-surface rounded-lg p-3 space-y-1">
                <div class="flex items-center justify-between text-[10px] uppercase tracking-wider text-ui-muted font-medium">
                    <span>Раунд · Поріг T4+</span>
                    <span class="text-purple-400 font-semibold tabular-nums">Ранг #${rc.cutoff_rank}</span>
                </div>
                <div class="text-lg font-bold tabular-nums">${formatDmg(rc.min_damage_for_purple)} <span class="text-xs font-normal text-ui-muted">dmg</span></div>
                <div class="flex items-center justify-between text-[11px] text-ui-secondary pt-1 border-t border-ui">
                    <span class="truncate">${rc.last_purple_item.name}</span>
                    <span class="truncate text-ui-muted">${rc.last_purple_player.username}</span>
                </div>
            </div>
        ` : `
            <div class="ui-surface rounded-lg p-3 flex items-center justify-center text-xs text-ui-muted min-h-[82px]">
                В раунді ще немає фіолу
            </div>
        `;

        const battleBlock = bc.has_purple ? `
            <div class="ui-surface rounded-lg p-3 space-y-1">
                <div class="flex items-center justify-between text-[10px] uppercase tracking-wider text-ui-muted font-medium">
                    <span>Битва · Поріг T4+</span>
                    <span class="text-amber-400 font-semibold tabular-nums">Ранг #${bc.cutoff_rank}</span>
                </div>
                <div class="text-lg font-bold tabular-nums">${formatDmg(bc.min_damage_for_purple)} <span class="text-xs font-normal text-ui-muted">dmg</span></div>
                <div class="flex items-center justify-between text-[11px] text-ui-secondary pt-1 border-t border-ui">
                    <span class="truncate">${bc.last_purple_item.name}</span>
                    <span class="truncate text-ui-muted">${bc.last_purple_player.username}</span>
                </div>
            </div>
        ` : `
            <div class="ui-surface rounded-lg p-3 flex items-center justify-center text-xs text-ui-muted min-h-[82px]">
                В заліку битви ще немає фіолу
            </div>
        `;

        return `
            <article class="ui-card rounded-lg p-3.5 sm:p-4 space-y-3">
                <div class="flex flex-wrap items-center justify-between gap-2 pb-2.5 border-b border-ui">
                    <div class="flex items-center gap-2 flex-wrap">
                        <h3 class="text-sm font-bold">${b.region.name}</h3>
                        ${typeBadge}
                        ${bountyBadge}
                        <span class="text-[11px] text-ui-muted tabular-nums">Раунд #${b.round.number}</span>
                    </div>
                    <div class="flex items-center gap-1.5 flex-wrap">
                        ${timeBadge}
                        <button type="button" onclick="openModal('${b.battleId}', 'round')" class="ui-btn h-7 px-2.5 rounded-md text-[11px]">
                            <i class="fa-solid fa-list-ol text-[10px]"></i> Рейтинг
                        </button>
                        <a href="${b.wareraUrl}" target="_blank" rel="noopener noreferrer" class="ui-btn-primary h-7 px-2.5 rounded-md text-[11px] inline-flex items-center gap-1">
                            <span>WarEra</span>
                            <i class="fa-solid fa-arrow-up-right-from-square text-[9px]"></i>
                        </a>
                    </div>
                </div>

                <div class="grid grid-cols-1 lg:grid-cols-12 gap-3 items-center">
                    <div class="lg:col-span-5 space-y-2">
                        <div class="flex items-center justify-between text-xs font-medium">
                            <span class="text-red-400 truncate">${b.attacker.name}</span>
                            <span class="tabular-nums text-ui-secondary px-2"><b>${attPts}</b> : <b>${defPts}</b></span>
                            <span class="text-blue-400 truncate">${b.defender.name}</span>
                        </div>
                        <div class="w-full h-2 bg-ui-muted rounded-full overflow-hidden flex">
                            <div class="bg-red-500 h-full" style="width:${attPercent}%"></div>
                            <div class="flex-1"></div>
                            <div class="bg-blue-500 h-full" style="width:${defPercent}%"></div>
                        </div>
                        <div class="flex items-center justify-between text-[11px] text-ui-muted tabular-nums">
                            <span>У раунді: ${formatDmg(b.round.totalDamage)} dmg</span>
                            <span>Тік #${b.round.currentTick || '—'}</span>
                        </div>
                    </div>

                    <div class="lg:col-span-7 grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                        ${roundBlock}
                        ${battleBlock}
                    </div>
                </div>
            </article>
        `;
    }).join('');
}

function openModal(battleId, scope) {
    const b = allBattles.find(x => x.battleId === battleId);
    if (!b) return;
    const cutoffData = scope === 'round' ? b.roundCutoff : b.battleCutoff;
    const title = scope === 'round' ? `Раунд #${b.round.number} — ${b.region.name}` : `Битва — ${b.region.name}`;

    document.getElementById('modalTitle').textContent = title;
    document.getElementById('modalSubtitle').textContent = `Учасників зі шкодою: ${cutoffData.ranks_count}`;

    const list = cutoffData.full_ranks || [];
    const listEl = document.getElementById('modalRanksList');
    if (!list.length) {
        listEl.innerHTML = `<p class="text-xs text-ui-muted text-center py-6">Дані про ранг відсутні</p>`;
    } else {
        listEl.innerHTML = list.map(r => {
            const tier = Number((r.item_info && r.item_info.tier) || 0);
            const isPurple = r.item_info && r.item_info.is_purple_plus;
            const badgeClass = tier >= 6 ? 'item-badge-mythic bg-red-500/20 text-red-400 border border-red-500/40'
                : (tier === 5 ? 'item-badge-legendary bg-amber-500/20 text-amber-400 border border-amber-500/40'
                : (isPurple ? 'item-badge-epic' : (tier === 3 ? 'item-badge-rare' : (tier === 2 ? 'item-badge-uncommon' : 'item-badge-none'))));
            const isCutoff = r.rank === cutoffData.cutoff_rank;
            const safeUid = typeof escapeHtml === 'function' ? escapeHtml(r.user_id ? r.user_id.slice(0, 8) + '...' : 'Unknown') : (r.user_id ? r.user_id.slice(0, 8) + '...' : 'Unknown');
            const safeName = typeof escapeHtml === 'function' ? escapeHtml(r.item_info ? r.item_info.name : '') : (r.item_info ? r.item_info.name : '');
            return `
                <div class="p-2.5 rounded-lg border ${isCutoff ? 'border-purple-500 bg-purple-500/5' : 'border-ui bg-ui-surface'} flex items-center justify-between gap-3 text-xs">
                    <div class="flex items-center gap-2.5 min-w-0">
                        <span class="w-6 text-center font-bold text-ui-muted tabular-nums">#${Number(r.rank) || 0}</span>
                        <div>
                            <div class="font-semibold truncate">${safeUid}</div>
                            <div class="text-[11px] text-ui-muted tabular-nums">${formatDmg(r.damage)} dmg</div>
                        </div>
                    </div>
                    <div class="flex items-center gap-1.5">
                        ${isCutoff ? '<span class="px-1.5 py-0.5 rounded bg-purple-500 text-white font-bold text-[10px]">ПОРІГ</span>' : ''}
                        <span class="px-2 py-0.5 rounded ${badgeClass} text-[11px] font-medium whitespace-nowrap">${safeName}</span>
                    </div>
                </div>
            `;
        }).join('');
    }
    document.getElementById('rankingModal').classList.remove('hidden');
}

function closeModal() {
    document.getElementById('rankingModal').classList.add('hidden');
}

window.addEventListener('keydown', e => { if (e.key === 'Escape') closeModal(); });
window.addEventListener('DOMContentLoaded', () => {
    fetchData();
    autoRefreshTimer = setInterval(() => {
        if (document.visibilityState === 'visible') fetchData(false);
    }, 30000);
});
