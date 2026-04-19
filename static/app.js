const state = {
    config: null,
    albums: [],
    items: [],
    subfolders: [],
    currentAlbum: null,
    currentFolder: '',
    showChildren: true,
    sortKey: 'time',
    sortDir: 'desc',
    current: null,
    status: null,
    columns: 4,
    desktopSidebarExpanded: window.innerWidth >= 980,
    infoLoadedFor: null,
    viewerScale: 1,
    viewerOffsetX: 0,
    viewerOffsetY: 0,
    viewerDistance: null,
    viewerPanStart: null,
    viewerPanBase: null,
    swipeStart: null,
    routeLock: false,
    lastGeneratedAt: 0,
    pendingHomeRefresh: false,
    currentConvertJobId: null,
    currentConvertJob: null,
    gridNodeMap: new Map(),
    lastItemCount: 0,
    lanShare: {
        enabled: false,
        all: true,
        album_ids: [],
        url: ''
    },
    thumbObserver: null,
    renderLimit: 180,
};

const el = {
    sidebar: document.getElementById('sidebar'),
    backdrop: document.getElementById('sidebarBackdrop'),
    menuBtn: document.getElementById('menuBtn'),
    desktopSidebarBtn: document.getElementById('desktopSidebarBtn'),
    closeSidebarBtn: document.getElementById('closeSidebarBtn'),
    showChildrenToggle: document.getElementById('showChildrenToggle'),
    sortKeySelect: document.getElementById('sortKeySelect'),
    sortDirSelect: document.getElementById('sortDirSelect'),
    externalAlbumList: document.getElementById('externalAlbumList'),
    internalAlbumList: document.getElementById('internalAlbumList'),
    columnsRange: document.getElementById('columnsRange'),
    pageTitle: document.getElementById('pageTitle'),
    statusLine: document.getElementById('statusLine'),
    searchInput: document.getElementById('searchInput'),
    grid: document.getElementById('grid'),
    breadcrumb: document.getElementById('breadcrumb'),
    viewer: document.getElementById('viewer'),
    viewerMedia: document.getElementById('viewerMedia'),
    viewerTitle: document.getElementById('viewerTitle'),
    viewerSub: document.getElementById('viewerSub'),
    infoBtn: document.getElementById('infoBtn'),
    convertBtn: document.getElementById('convertBtn'),
    transferBtn: document.getElementById('transferBtn'),
    deleteBtn: document.getElementById('deleteBtn'),
    backFromViewer: document.getElementById('backFromViewer'),
    outputFormat: document.getElementById('outputFormat'),
    videoCodec: document.getElementById('videoCodec'),
    videoCodecRow: document.getElementById('videoCodecRow'),
    importTarget: document.getElementById('importTarget'),
    transferTargetRow: document.getElementById('transferTargetRow'),
    infoPanel: document.getElementById('infoPanel'),
    infoBox: document.getElementById('infoBox'),
    jobPanel: document.getElementById('jobPanel'),
    jobLabel: document.getElementById('jobLabel'),
    jobPercent: document.getElementById('jobPercent'),
    jobBarInner: document.getElementById('jobBarInner'),
    convertDialog: document.getElementById('convertDialog'),
    closeConvertBtn: document.getElementById('closeConvertBtn'),
    convertPreview: document.getElementById('convertPreview'),
    convertResult: document.getElementById('convertResult'),
    convertJobPanel: document.getElementById('convertJobPanel'),
    convertJobLabel: document.getElementById('convertJobLabel'),
    convertJobPercent: document.getElementById('convertJobPercent'),
    convertJobBarInner: document.getElementById('convertJobBarInner'),
    convertActions: document.getElementById('convertActions'),
    shareConvertedBtn: document.getElementById('shareConvertedBtn'),
    downloadConvertedBtn: document.getElementById('downloadConvertedBtn'),
    lanShareBtn: document.getElementById('lanShareBtn'),
    lanShareDialog: document.getElementById('lanShareDialog'),
    closeLanShareBtn: document.getElementById('closeLanShareBtn'),
    lanShareEnabled: document.getElementById('lanShareEnabled'),
    lanShareAll: document.getElementById('lanShareAll'),
    lanShareAlbumChecks: document.getElementById('lanShareAlbumChecks'),
    lanShareUrlWrap: document.getElementById('lanShareUrlWrap'),
    lanShareUrl: document.getElementById('lanShareUrl'),
    copyLanShareUrlBtn: document.getElementById('copyLanShareUrlBtn'),
    saveLanShareBtn: document.getElementById('saveLanShareBtn'),
};

function escapeHtml(s) {
    return String(s || '').replace(/[&<>"']/g, ch => ({
        '&': '&amp;',
        '<': '&lt;',
        '>': '&gt;',
        '"': '&quot;',
        "'": '&#39;'
    } [ch]));
}

function isMobile() {
    return window.innerWidth < 980;
}

function currentAlbumObj() {
    return state.albums.find(a => a.id === state.currentAlbum) || null;
}

function formatSize(bytes) {
    const units = ['B', 'KB', 'MB', 'GB', 'TB'];
    let n = Number(bytes || 0),
        i = 0;
    while (n >= 1024 && i < units.length - 1) {
        n /= 1024;
        i += 1;
    }
    return `${n.toFixed(n >= 100 || i === 0 ? 0 : 1)} ${units[i]}`;
}

function formatDuration(seconds) {
    if (seconds == null) return '';
    const total = Math.max(0, Math.round(Number(seconds)));
    const h = String(Math.floor(total / 3600)).padStart(2, '0');
    const m = String(Math.floor((total % 3600) / 60)).padStart(2, '0');
    const s = String(total % 60).padStart(2, '0');
    return `${h}:${m}:${s}`;
}
async function fetchJson(url, options) {
    const res = await fetch(url, options);
    if (!res.ok) throw new Error(await res.text() || `${res.status}`);
    return await res.json();
}

function debounce(fn, ms) {
    let t = null;
    return (...args) => {
        clearTimeout(t);
        t = setTimeout(() => fn(...args), ms);
    };
}
const THUMB_PLACEHOLDER = `data:image/svg+xml;utf8,${encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 360 360"><rect width="360" height="360" fill="#0b1017"/><rect x="92" y="92" width="176" height="176" rx="28" fill="#1a2230"/><circle cx="146" cy="146" r="18" fill="#304158"/><path d="M104 234l56-56 42 42 30-30 24 44H104z" fill="#304158"/></svg>')}`;
const FORMAT_LABELS = {
    copy: 'copy',
    avif: 'avif',
    webp: 'webp',
    jpg: 'jpg',
    png: 'png',
    gif: 'gif',
    mp4: 'mp4',
    mkv: 'mkv',
    mov: 'mov',
    webm: 'webm',
};
const VIDEO_FORMATS = new Set(['mp4', 'mkv', 'mov', 'webm']);
const CODEC_OPTIONS_BY_FORMAT = {
    mp4: ['auto', 'h264', 'h265', 'av1', 'vp9', 'mpeg4'],
    mkv: ['auto', 'h264', 'h265', 'av1', 'vp9', 'vp8', 'prores', 'mpeg4'],
    mov: ['auto', 'h264', 'h265', 'av1', 'prores', 'mpeg4', 'vp9'],
    webm: ['auto', 'av1', 'vp9', 'vp8'],
};

function codecLabel(value) {
    const items = state.config?.video_codec_options || [];
    const matched = items.find(x => x.value === value);
    return matched?.label || value;
}

function currentOutputSettings() {
    return {
        format: el.outputFormat.value,
        video_codec: el.videoCodec.value || 'auto',
    };
}

function supportsAnimatedImageOutputs(item) {
    return item?.media_type === 'image' && !!item?.animated;
}

function outputFormatsForItem(item) {
    if (!item) return [];
    if (item.media_type === 'video') return ['copy', 'mp4', 'mkv', 'mov', 'webm', 'gif'];
    if (supportsAnimatedImageOutputs(item)) return ['copy', 'avif', 'gif', 'mp4', 'mkv', 'mov', 'webm', 'webp', 'jpg', 'png'];
    return ['copy', 'avif', 'webp', 'jpg', 'png', 'gif'];
}

function fillVideoCodecOptions() {
    const format = el.outputFormat.value;
    const values = CODEC_OPTIONS_BY_FORMAT[format] || [];
    el.videoCodec.innerHTML = '';
    el.videoCodecRow.classList.toggle('hidden', values.length === 0);
    for (const v of values) {
        const opt = document.createElement('option');
        opt.value = v;
        opt.textContent = codecLabel(v);
        el.videoCodec.appendChild(opt);
    }
    if (values.length) {
        el.videoCodec.value = values.includes(el.videoCodec.value) ? el.videoCodec.value : 'auto';
    }
}


function setSidebar(open) {
    if (!isMobile()) return;
    el.sidebar.classList.toggle('open', open);
    el.backdrop.classList.toggle('show', open);
}

function setDesktopSidebarExpanded(expanded) {
    state.desktopSidebarExpanded = expanded;
    el.sidebar.classList.toggle('collapsed', !expanded);
}

function applyColumns(value) {
    state.columns = Math.max(2, Math.min(8, Number(value) || 4));
    el.columnsRange.value = String(state.columns);
    renderGrid();
}

function ensureThumbObserver() {
    if (state.thumbObserver || !('IntersectionObserver' in window)) return;
    state.thumbObserver = new IntersectionObserver((entries) => {
        for (const entry of entries) {
            if (!entry.isIntersecting) continue;
            const img = entry.target;
            const realSrc = img.dataset.src || '';
            if (realSrc && img.src !== realSrc) img.src = realSrc;
            img.classList.remove('thumb-pending');
            state.thumbObserver.unobserve(img);
        }
    }, {
        rootMargin: '240px 0px'
    });
}

function observeThumb(img) {
    ensureThumbObserver();
    if (!state.thumbObserver) {
        const realSrc = img.dataset.src || '';
        if (realSrc) img.src = realSrc;
        img.classList.remove('thumb-pending');
        return;
    }
    state.thumbObserver.observe(img);
}

function maybeIncreaseRenderLimit() {
    if (state.renderLimit >= state.items.length) return;
    const nearBottom = window.innerHeight + window.scrollY > document.body.scrollHeight - 900;
    if (!nearBottom) return;
    state.renderLimit = Math.min(state.items.length, state.renderLimit + 120);
    renderGrid();
}

function parseHash() {
    const params = new URLSearchParams(location.hash.startsWith('#') ? location.hash.slice(1) : location.hash);
    return {
        album: params.get('album') || null,
        folder: params.get('folder') || '',
        children: params.get('children') !== '0',
        sort: params.get('sort') || 'time',
        order: params.get('order') || 'desc',
        item: params.get('item') || null,
        modal: params.get('modal') || null,
    };
}

function syncHash(push = true) {
    const params = new URLSearchParams();
    if (state.currentAlbum) params.set('album', state.currentAlbum);
    if (state.currentFolder) params.set('folder', state.currentFolder);
    if (!state.showChildren) params.set('children', '0');
    if (state.sortKey !== 'time') params.set('sort', state.sortKey);
    if (state.sortDir !== 'desc') params.set('order', state.sortDir);
    if (el.viewer.open && state.current) params.set('item', state.current.id);
    if (el.convertDialog.open && state.current) params.set('modal', 'convert');
    const next = params.toString();
    const cur = location.hash.startsWith('#') ? location.hash.slice(1) : location.hash;
    if (cur === next) return;
    state.routeLock = true;
    if (push) {
        location.hash = next;
        setTimeout(() => {
            state.routeLock = false;
        }, 0);
    } else {
        history.replaceState(null, '', next ? `#${next}` : `${location.pathname}${location.search}`);
        state.routeLock = false;
    }
}


function sameFolders(a, b) {
    if (a.length !== b.length) return false;
    for (let i = 0; i < a.length; i += 1) {
        if (a[i].folder_rel !== b[i].folder_rel || a[i].name !== b[i].name || a[i].item_count !== b[i].item_count) return false;
    }
    return true;
}

function sameItems(a, b) {
    if (a.length !== b.length) return false;
    for (let i = 0; i < a.length; i += 1) {
        const x = a[i],
            y = b[i];
        if (x.id !== y.id) return false;
        if (x.thumb_ready !== y.thumb_ready) return false;
        if ((x.thumb_rel || '') !== (y.thumb_rel || '')) return false;
        if ((x.duration || 0) !== (y.duration || 0)) return false;
        if ((x.mtime || 0) !== (y.mtime || 0)) return false;
    }
    return true;
}

function fillImportTargets(targets) {
    el.importTarget.innerHTML = '';
    for (const target of targets) {
        const opt = document.createElement('option');
        opt.value = target.path;
        opt.textContent = target.label;
        el.importTarget.appendChild(opt);
    }
}

function fillOutputFormats() {
    el.outputFormat.innerHTML = '';
    if (!state.current) return;
    const values = outputFormatsForItem(state.current);
    for (const v of values) {
        const opt = document.createElement('option');
        opt.value = v;
        opt.textContent = FORMAT_LABELS[v] || v;
        el.outputFormat.appendChild(opt);
    }
    if (state.current.album_type === 'external') {
        const preferred = state.current.media_type === 'video' ?
            (state.config.default_internal_video_format || 'mp4') :
            (state.config.default_internal_image_format || 'avif');
        el.outputFormat.value = values.includes(preferred) ? preferred : values[0];
    }
    fillVideoCodecOptions();
}

async function loadConfig() {
    state.config = await fetchJson('/api/config');
    state.albums = state.config.albums || [];
    const canManageLanShare = !!state.config.can_manage_lan_share;
    el.lanShareBtn.classList.toggle('hidden', !canManageLanShare);
    if (!canManageLanShare && el.lanShareDialog.open) el.lanShareDialog.close();
    const route = parseHash();
    state.currentAlbum = route.album || state.currentAlbum || (state.albums[0] && state.albums[0].id) || null;
    state.currentFolder = route.folder || '';
    state.showChildren = route.children;
    state.sortKey = route.sort;
    state.sortDir = route.order;
    el.showChildrenToggle.checked = state.showChildren;
    el.sortKeySelect.value = state.sortKey;
    el.sortDirSelect.value = state.sortDir;
    fillImportTargets(state.config.internal_targets || []);
    state.lanShare = state.config.lan_share || state.lanShare;
    renderAlbums(state.albums);
}

async function loadStatus() {
    state.status = await fetchJson('/api/status');
}
async function loadMedia({
    preserveScroll = true
} = {}) {
    const params = new URLSearchParams();
    if (state.currentAlbum) params.set('root_id', state.currentAlbum);
    if (state.currentFolder) params.set('folder', state.currentFolder);
    params.set('recursive', state.showChildren ? '0' : '1');
    params.set('sort', state.sortKey);
    params.set('order', state.sortDir);
    const q = el.searchInput.value.trim();
    if (q) params.set('q', q);
    const scrollY = preserveScroll ? window.scrollY : 0;
    const data = await fetchJson(`/api/media?${params.toString()}`);
    const nextItems = data.items || [];
    const nextFolders = data.subfolders || [];
    const hadContent = state.items.length > 0 || state.subfolders.length > 0 || el.grid.children.length > 0;

    // Ignore transient empty snapshots while backend is still scanning.
    if (state.status?.running && hadContent && nextItems.length === 0 && nextFolders.length === 0) {
        return data;
    }

    const itemsChanged = !sameItems(state.items, nextItems);
    const foldersChanged = !sameFolders(state.subfolders, nextFolders);
    const albumChanged = JSON.stringify((data.albums || []).map(a => [a.id, a.item_count, a.folder_count])) !== JSON.stringify((state.albums || []).map(a => [a.id, a.item_count, a.folder_count]));
    const headerChanged = (data.current_album?.id || '') !== (currentAlbumObj()?.id || '') || (data.folder_rel || '') !== state.currentFolder;

    if (!itemsChanged && !foldersChanged && !albumChanged && !headerChanged) {
        state.lastGeneratedAt = Number(state.status?.generated_at || state.lastGeneratedAt || 0);
        state.lastItemCount = Number(state.status?.item_count || state.lastItemCount || 0);
        state.pendingHomeRefresh = false;
        return data;
    }

    state.items = nextItems;
    state.subfolders = nextFolders;
    if (itemsChanged || foldersChanged) state.renderLimit = Math.min(180, nextItems.length || 180);
    if (albumChanged) {
        state.albums = data.albums || state.albums;
        renderAlbums(data.albums || []);
    }
    renderHeader(data.current_album, data.folder_rel, data.breadcrumb || []);
    refreshAlbumActiveState();
    renderGrid();
    if (preserveScroll) requestAnimationFrame(() => window.scrollTo(0, scrollY));
    state.lastGeneratedAt = Number(state.status?.generated_at || state.lastGeneratedAt || 0);
    state.lastItemCount = Number(state.status?.item_count || state.lastItemCount || 0);
    state.pendingHomeRefresh = false;
    return data;
}
async function restoreRouteDialogs() {
    const route = parseHash();
    if (route.item) {
        const found = state.items.find(x => x.id === route.item);
        if (found && (!state.current || state.current.id !== found.id || !el.viewer.open)) openViewer(found.id, false);
    } else if (el.viewer.open) {
        closeViewer(false);
    }
    if (route.modal === 'convert' && el.viewer.open) {
        if (!el.convertDialog.open) openConvertDialog(false);
    } else if (el.convertDialog.open) {
        closeConvertDialog(false, false);
    }
}
async function applyRouteFromHash() {
    const route = parseHash();
    if (route.album) state.currentAlbum = route.album;
    state.currentFolder = route.folder || '';
    state.showChildren = route.children;
    state.sortKey = route.sort;
    state.sortDir = route.order;
    el.showChildrenToggle.checked = state.showChildren;
    el.sortKeySelect.value = state.sortKey;
    el.sortDirSelect.value = state.sortDir;
    await loadMedia({
        preserveScroll: true
    });
    await restoreRouteDialogs();
}

function refreshAlbumActiveState() {
    for (const btn of document.querySelectorAll('.album-btn[data-album-id]')) {
        btn.classList.toggle('active', btn.dataset.albumId === state.currentAlbum);
    }
}

function renderAlbums(albums) {
    const external = albums.filter(a => a.type === 'external');
    const internal = albums.filter(a => a.type === 'internal');
    const renderList = (node, list) => {
        node.innerHTML = '';
        for (const album of list) {
            const btn = document.createElement('button');
            btn.className = `album-btn slim ${album.id === state.currentAlbum ? 'active' : ''}`;
            btn.dataset.albumId = album.id;
            btn.innerHTML = `<div class="album-btn-title">${escapeHtml(album.name)}</div><div class="album-btn-path">${escapeHtml(album.path)}</div>`;
            btn.onclick = async () => {
                state.currentAlbum = album.id;
                state.currentFolder = '';
                syncHash(true);
                await loadMedia({
                    preserveScroll: false
                });
                if (isMobile()) setSidebar(false);
            };
            node.appendChild(btn);
        }
    };
    renderList(el.externalAlbumList, external);
    renderList(el.internalAlbumList, internal);
    refreshAlbumActiveState();
}

function renderLanShareState() {
    el.lanShareEnabled.checked = !!state.lanShare.enabled;
    el.lanShareAll.checked = !!state.lanShare.all;
    el.lanShareAlbumChecks.innerHTML = '';
    for (const album of state.albums) {
        const row = document.createElement('label');
        row.className = 'check-row';
        const checked = state.lanShare.all || (state.lanShare.album_ids || []).includes(album.id);
        row.innerHTML = `<input type="checkbox" data-album-id="${escapeHtml(album.id)}" ${checked ? 'checked' : ''} ${state.lanShare.all ? 'disabled' : ''}><span>${escapeHtml(album.name)}</span><small>${escapeHtml(album.path)}</small>`;
        el.lanShareAlbumChecks.appendChild(row);
    }
    const showUrl = !!state.lanShare.enabled;
    el.lanShareUrlWrap.classList.toggle('hidden', !showUrl);
    el.lanShareUrl.value = state.lanShare.url || '';
}

function renderHeader(album, folderRel, breadcrumb) {
    el.pageTitle.textContent = album ? `${album.name}${folderRel ? ' / ' + folderRel.split('/').slice(-1)[0] : ''}` : '相册';
    const parts = [];
    if (album) parts.push(`${album.name} · ${album.item_count || 0} 项`);
    else if (state.status?.item_count != null) parts.push(`${state.status.item_count} 项`);
    if (state.status?.running) parts.push('索引中');
    el.statusLine.textContent = parts.join(' · ');
    el.breadcrumb.innerHTML = '';
    if (!album) return;
    const list = [{
        name: album.name,
        folder_rel: ''
    }, ...(breadcrumb || []).slice(1)];
    list.forEach((crumb, i) => {
        if (i) {
            const sep = document.createElement('span');
            sep.className = 'crumb-sep';
            sep.textContent = '/';
            el.breadcrumb.appendChild(sep);
        }
        const btn = document.createElement('button');
        btn.className = 'crumb';
        btn.textContent = crumb.name;
        btn.onclick = async () => {
            state.currentFolder = crumb.folder_rel || '';
            syncHash(true);
            await loadMedia({
                preserveScroll: false
            });
        };
        el.breadcrumb.appendChild(btn);
    });
}

function makeFolderTile(folder) {
    const btn = document.createElement('button');
    btn.className = 'folder-tile';
    return updateFolderTile(btn, folder);
}

function updateFolderTile(btn, folder) {
    btn.className = 'folder-tile';
    btn.dataset.key = `folder:${folder.folder_rel}`;
    const nextName = folder.name || '';
    if (btn.dataset.name !== nextName) {
        btn.innerHTML = `<div class="folder-card-icon">🗀</div><div class="folder-card-name" title="${escapeHtml(folder.name)}">${escapeHtml(folder.name)}</div>`;
        btn.dataset.name = nextName;
    }
    btn.onclick = async () => {
        state.currentFolder = folder.folder_rel;
        syncHash(true);
        await loadMedia({
            preserveScroll: false
        });
    };
    return btn;
}

function makeMediaTile(item) {
    const node = document.createElement('article');
    node.className = 'media-card square-only';
    return updateMediaTile(node, item);
}

function updateMediaTile(node, item) {
    node.className = 'media-card square-only';
    node.dataset.key = `item:${item.id}`;
    const src = item.thumb_ready && item.thumb_rel ? `/thumb?path=${encodeURIComponent(item.thumb_rel)}` : '';
    const duration = item.media_type === 'video' ? formatDuration(item.duration) : '';
    const signature = `${src}|${item.media_type}|${duration}|${item.name}|${item.thumb_ready ? 1 : 0}`;
    if (node.dataset.signature !== signature) {
        const overlay = item.media_type === 'video' ? `<div class="video-duration">${duration}</div><div class="video-icon">▶</div>` : '';
        node.innerHTML = `<div class="thumb-wrap square"><img loading="lazy" class="thumb-pending" data-src="${src}" src="${THUMB_PLACEHOLDER}" alt="${escapeHtml(item.name)}">${overlay}</div>`;
        node.dataset.signature = signature;
        const img = node.querySelector('img');
        if (img) {
            if (src) observeThumb(img);
            else img.classList.add('thumb-pending');
        }
    } else {
        const img = node.querySelector('img');
        if (img && src && img.dataset.src !== src) {
            img.dataset.src = src;
            img.src = THUMB_PLACEHOLDER;
            img.classList.add('thumb-pending');
            observeThumb(img);
        }
    }
    node.onclick = () => openViewer(item.id, true);
    return node;
}

function buildGridEntries() {
    const entries = [];
    const folders = state.showChildren ? state.subfolders : [];
    for (const folder of folders) entries.push({
        key: `folder:${folder.folder_rel}`,
        type: 'folder',
        data: folder
    });
    if (folders.length && state.items.length) {
        const remainder = folders.length % state.columns;
        if (remainder !== 0) entries.push({
            key: `spacer:${state.currentAlbum}:${state.currentFolder}:${folders.length}`,
            type: 'spacer',
            span: state.columns - remainder
        });
    }
    const visibleItems = state.items.slice(0, state.renderLimit);
    for (const item of visibleItems) entries.push({
        key: `item:${item.id}`,
        type: 'item',
        data: item
    });
    if (state.renderLimit < state.items.length) entries.push({
        key: `more:${state.renderLimit}`,
        type: 'more'
    });
    return entries;
}

function renderGrid() {
    el.grid.style.setProperty('--columns', String(state.columns));
    const entries = buildGridEntries();
    if (!entries.length) {
        let empty = state.gridNodeMap.get('__empty__');
        if (!empty) {
            empty = document.createElement('div');
            empty.className = 'empty-state';
            empty.dataset.key = '__empty__';
            state.gridNodeMap.set('__empty__', empty);
        }
        if (empty.innerHTML !== `<div class="empty-title">这里还没有内容</div>`) empty.innerHTML = `<div class="empty-title">这里还没有内容</div>`;
        if (el.grid.children.length !== 1 || el.grid.firstElementChild !== empty) {
            el.grid.replaceChildren(empty);
        }
        return;
    }
    if (state.gridNodeMap.has('__empty__')) state.gridNodeMap.delete('__empty__');
    const desiredKeys = entries.map(e => e.key);
    const currentKeys = Array.from(el.grid.children).map(node => node.dataset.key || '');

    // Remove obsolete nodes only.
    for (const node of Array.from(el.grid.children)) {
        const key = node.dataset.key || '';
        if (!desiredKeys.includes(key)) {
            node.remove();
            state.gridNodeMap.delete(key);
        }
    }

    // Insert or move nodes in place without rebuilding the whole grid.
    for (let i = 0; i < entries.length; i += 1) {
        const entry = entries[i];
        let node = state.gridNodeMap.get(entry.key);
        if (!node) {
            if (entry.type === 'folder') node = makeFolderTile(entry.data);
            else if (entry.type === 'item') node = makeMediaTile(entry.data);
            else if (entry.type === 'more') {
                node = document.createElement('div');
                node.className = 'load-more';
                node.dataset.key = entry.key;
                node.textContent = `继续加载 (${state.renderLimit}/${state.items.length})`;
            } else {
                node = document.createElement('div');
                node.className = 'folder-spacer';
                node.dataset.key = entry.key;
            }
            state.gridNodeMap.set(entry.key, node);
        } else {
            if (entry.type === 'folder') updateFolderTile(node, entry.data);
            else if (entry.type === 'item') updateMediaTile(node, entry.data);
            else if (entry.type === 'more') {
                node.className = 'load-more';
                node.textContent = `继续加载 (${state.renderLimit}/${state.items.length})`;
            }
        }
        if (entry.type === 'spacer') {
            node.className = 'folder-spacer';
            node.style.gridColumn = `span ${entry.span}`;
            node.dataset.key = entry.key;
        } else if (entry.type === 'more') {
            node.className = 'load-more';
            node.style.gridColumn = '1 / -1';
            node.dataset.key = entry.key;
        }
        const currentNodeAtIndex = el.grid.children[i];
        if (currentNodeAtIndex !== node) {
            el.grid.insertBefore(node, currentNodeAtIndex || null);
        }
    }
    requestAnimationFrame(() => maybeIncreaseRenderLimit());
}

function viewerElement() {
    return el.viewerMedia.querySelector('img,video');
}

function renderViewerTransform() {
    const media = viewerElement();
    if (!media) return;
    media.style.transform = `translate(${state.viewerOffsetX}px, ${state.viewerOffsetY}px) scale(${state.viewerScale})`;
    media.style.cursor = state.viewerScale > 1.05 ? (state.viewerPanStart ? 'grabbing' : 'grab') : 'auto';
}

function resetViewerTransform() {
    state.viewerScale = 1;
    state.viewerOffsetX = 0;
    state.viewerOffsetY = 0;
    state.viewerPanStart = null;
    state.viewerPanBase = null;
    renderViewerTransform();
}

function applyViewerScale(scale) {
    state.viewerScale = Math.max(1, scale);
    if (state.viewerScale <= 1.0001) {
        state.viewerScale = 1;
        state.viewerOffsetX = 0;
        state.viewerOffsetY = 0;
    }
    renderViewerTransform();
}

function startViewerPan(x, y) {
    if (state.viewerScale <= 1.05) return false;
    state.viewerPanStart = {
        x,
        y
    };
    state.viewerPanBase = {
        x: state.viewerOffsetX,
        y: state.viewerOffsetY
    };
    renderViewerTransform();
    return true;
}

function updateViewerPan(x, y) {
    if (!state.viewerPanStart || !state.viewerPanBase) return;
    const panSpeed = 1.5;
    state.viewerOffsetX = state.viewerPanBase.x + (x - state.viewerPanStart.x) * panSpeed;
    state.viewerOffsetY = state.viewerPanBase.y + (y - state.viewerPanStart.y) * panSpeed;
    renderViewerTransform();
}

function endViewerPan() {
    state.viewerPanStart = null;
    state.viewerPanBase = null;
    renderViewerTransform();
}

function currentIndex() {
    return state.current ? state.items.findIndex(x => x.id === state.current.id) : -1;
}

function changeViewerBy(delta) {
    const idx = currentIndex();
    if (idx < 0) return;
    const next = state.items[idx + delta];
    if (next) openViewer(next.id, true);
}

function openViewer(id, pushHash = true) {
    const item = state.items.find(x => x.id === id);
    if (!item) return;
    state.current = item;
    state.infoLoadedFor = null;
    fillOutputFormats();
    el.infoPanel.classList.add('hidden');
    el.jobPanel.classList.add('hidden');
    el.viewerTitle.textContent = item.name;
    el.viewerSub.textContent = `${item.album_name} · ${formatSize(item.size)}`;
    el.convertBtn.textContent = '转换';
    el.transferBtn.textContent = item.album_type === 'internal' ? '导出' : '导入';
    el.transferTargetRow.classList.toggle('hidden', item.album_type !== 'external');
    if (item.media_type === 'image') {
        el.viewerMedia.innerHTML = `<img src="/media?path=${encodeURIComponent(item.path)}" alt="${escapeHtml(item.name)}">`;
    } else {
        el.viewerMedia.innerHTML = `<video controls autoplay playsinline src="/media?path=${encodeURIComponent(item.path)}"></video>`;
    }
    resetViewerTransform();
    if (!el.viewer.open) el.viewer.showModal();
    if (pushHash) syncHash(true);
}

function closeViewer(sync = true) {
    if (el.convertDialog.open) closeConvertDialog(false, false);
    if (el.viewer.open) el.viewer.close();
    resetViewerTransform();
    state.current = null;
    if (sync) syncHash(false);
    if (state.pendingHomeRefresh) loadMedia({
        preserveScroll: true
    }).catch(console.error);
}
async function toggleInfo() {
    if (!state.current) return;
    el.infoPanel.classList.toggle('hidden');
    if (el.infoPanel.classList.contains('hidden')) return;
    if (state.infoLoadedFor === state.current.id) return;
    const data = await fetchJson(`/api/media/${state.current.id}/info`);
    state.infoLoadedFor = state.current.id;
    el.infoBox.textContent = JSON.stringify(data, null, 2);
}

function showJob(label, progress) {
    el.jobPanel.classList.remove('hidden');
    el.jobLabel.textContent = label;
    el.jobPercent.textContent = `${progress}%`;
    el.jobBarInner.style.width = `${progress}%`;
}

function showConvertJob(label, progress) {
    el.convertJobPanel.classList.remove('hidden');
    el.convertJobLabel.textContent = label;
    el.convertJobPercent.textContent = `${progress}%`;
    el.convertJobBarInner.style.width = `${progress}%`;
}
async function watchJob(jobId, label, setter = showJob) {
    for (;;) {
        const job = await fetchJson(`/api/jobs/${jobId}`);
        setter(label, job.progress || 0);
        if (job.status === 'done') return job;
        if (job.status === 'error') throw new Error(job.error || `${label}失败`);
        await new Promise(r => setTimeout(r, 250));
    }
}
async function openConvertDialog(pushHash = true) {
    if (!state.current) return;
    el.convertPreview.classList.add('hidden');
    el.convertPreview.innerHTML = '';
    el.convertActions.classList.add('hidden');
    el.convertResult.textContent = '准备中';
    showConvertJob('转换中', 0);
    if (!el.convertDialog.open) el.convertDialog.showModal();
    if (pushHash) syncHash(true);
    const start = await fetchJson(`/api/media/${state.current.id}/convert`, {
        method: 'POST',
        headers: {
            'Content-Type': 'application/json'
        },
        body: JSON.stringify(currentOutputSettings())
    });
    state.currentConvertJobId = start.job_id;
    try {
        const job = await watchJob(start.job_id, '转换中', showConvertJob);
        state.currentConvertJob = job;
        el.convertResult.textContent = job.result_path || job.filename || '完成';
        const previewSrc = `/media?path=${encodeURIComponent(job.result_path)}`;
        if ((job.mime || '').startsWith('image/')) {
            el.convertPreview.innerHTML = `<img src="${previewSrc}" alt="preview">`;
        } else {
            el.convertPreview.innerHTML = `<video controls playsinline src="${previewSrc}"></video>`;
        }
        el.convertPreview.classList.remove('hidden');
        el.convertActions.classList.remove('hidden');
    } catch (err) {
        if (String(err.message || '').includes('cancelled')) {
            el.convertResult.textContent = '已取消';
            return;
        }
        throw err;
    } finally {
        state.currentConvertJobId = null;
    }
}
async function closeConvertDialog(sync = true, cancel = true) {
    if (cancel && state.currentConvertJobId) {
        try {
            await fetchJson(`/api/jobs/${state.currentConvertJobId}/cancel`, {
                method: 'POST'
            });
        } catch (_) {}
    }
    if (el.convertDialog.open) el.convertDialog.close();
    el.convertPreview.classList.add('hidden');
    el.convertActions.classList.add('hidden');
    if (sync) syncHash(false);
}
async function shareConverted() {
    if (!state.currentConvertJob || !state.currentConvertJob.id) return;
    await fetchJson(`/api/jobs/${state.currentConvertJob.id}/share`, {
        method: 'POST'
    });
}

function downloadConverted() {
    if (!state.currentConvertJob?.download_url) return;
    const a = document.createElement('a');
    a.href = state.currentConvertJob.download_url;
    a.download = state.currentConvertJob.filename || state.current?.name || 'file';
    document.body.appendChild(a);
    a.click();
    a.remove();
}
async function shareCurrent() {
    if (!state.current) return;
    const start = await fetchJson(`/api/media/${state.current.id}/share`, {
        method: 'POST',
        headers: {
            'Content-Type': 'application/json'
        },
        body: JSON.stringify(currentOutputSettings())
    });
    await watchJob(start.job_id, '分享处理中');
    el.jobPanel.classList.add('hidden');
}

async function transferCurrent() {
    if (!state.current) return;
    if (state.current.album_type === 'internal') {
        const start = await fetchJson(`/api/media/${state.current.id}/export`, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json'
            },
            body: JSON.stringify(currentOutputSettings())
        });
        const job = await watchJob(start.job_id, '导出处理中');
        alert(`已导出到 ${job.result_path}`);
    } else {
        const start = await fetchJson(`/api/media/${state.current.id}/import`, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json'
            },
            body: JSON.stringify({
                ...currentOutputSettings(),
                target_dir: el.importTarget.value
            })
        });
        const job = await watchJob(start.job_id, '导入处理中');
        alert(`已导入到 ${job.result_path}`);
        if (!el.viewer.open) await loadMedia({
            preserveScroll: true
        });
        else state.pendingHomeRefresh = true;
    }
    el.jobPanel.classList.add('hidden');
}
async function deleteCurrent() {
    if (!state.current) return;
    if (!confirm(`删除 ${state.current.name} ?`)) return;
    await fetchJson(`/api/media/${state.current.id}/delete`, {
        method: 'POST'
    });
    closeViewer(true);
    await loadStatus();
    await loadMedia({
        preserveScroll: true
    });
}

function bindPinchGrid() {
    const zone = document.getElementById('gridWrap');
    let distance = null;
    zone.addEventListener('touchstart', (e) => {
        if (e.touches.length === 2) distance = Math.hypot(e.touches[0].clientX - e.touches[1].clientX, e.touches[0].clientY - e.touches[1].clientY);
    }, {
        passive: true
    });
    zone.addEventListener('touchmove', (e) => {
        if (e.touches.length !== 2 || distance == null) return;
        const next = Math.hypot(e.touches[0].clientX - e.touches[1].clientX, e.touches[0].clientY - e.touches[1].clientY);
        const delta = next - distance;
        if (Math.abs(delta) > 35) {
            applyColumns(state.columns + (delta < 0 ? 1 : -1));
            distance = next;
        }
    }, {
        passive: true
    });
    zone.addEventListener('touchend', () => {
        distance = null;
    }, {
        passive: true
    });
    zone.addEventListener('wheel', (e) => {
        if (!e.ctrlKey) return;
        e.preventDefault();
        applyColumns(state.columns + (e.deltaY > 0 ? 1 : -1));
    }, {
        passive: false
    });
}

function bindViewerGestures() {
    el.viewerMedia.addEventListener('wheel', (e) => {
        if (!el.viewer.open) return;
        e.preventDefault();
        applyViewerScale(state.viewerScale + (e.deltaY < 0 ? 0.18 : -0.18));
    }, {
        passive: false
    });
    el.viewerMedia.addEventListener('dblclick', () => {
        if (state.viewerScale > 1) resetViewerTransform();
        else applyViewerScale(2);
    });
    el.viewerMedia.addEventListener('mousedown', (e) => {
        if (!el.viewer.open || e.button !== 0) return;
        const media = viewerElement();
        if (!media || !e.target.closest('img,video')) return;
        if (!startViewerPan(e.clientX, e.clientY)) return;
        e.preventDefault();
    });
    window.addEventListener('mousemove', (e) => {
        if (!state.viewerPanStart) return;
        e.preventDefault();
        updateViewerPan(e.clientX, e.clientY);
    });
    window.addEventListener('mouseup', () => {
        if (state.viewerPanStart) endViewerPan();
    });
    el.viewerMedia.addEventListener('touchstart', (e) => {
        if (e.touches.length === 2) {
            state.viewerDistance = Math.hypot(e.touches[0].clientX - e.touches[1].clientX, e.touches[0].clientY - e.touches[1].clientY);
            state.swipeStart = null;
            state.viewerPanStart = null;
            state.viewerPanBase = null;
        } else if (e.touches.length === 1) {
            const touch = e.touches[0];
            if (!startViewerPan(touch.clientX, touch.clientY)) {
                state.swipeStart = {
                    x: touch.clientX,
                    y: touch.clientY
                };
            } else {
                state.swipeStart = null;
            }
        }
    }, {
        passive: true
    });
    el.viewerMedia.addEventListener('touchmove', (e) => {
        if (e.touches.length === 2 && state.viewerDistance != null) {
            const next = Math.hypot(e.touches[0].clientX - e.touches[1].clientX, e.touches[0].clientY - e.touches[1].clientY);
            if (state.viewerDistance > 0) {
                const ratio = next / state.viewerDistance;
                applyViewerScale(state.viewerScale * ratio);
            }
            state.viewerDistance = next;
            return;
        }
        if (e.touches.length === 1 && state.viewerPanStart) {
            e.preventDefault();
            updateViewerPan(e.touches[0].clientX, e.touches[0].clientY);
        }
    }, {
        passive: false
    });
    el.viewerMedia.addEventListener('touchend', (e) => {
        if (state.swipeStart && state.viewerScale <= 1.05 && e.changedTouches.length === 1) {
            const dx = e.changedTouches[0].clientX - state.swipeStart.x;
            const dy = e.changedTouches[0].clientY - state.swipeStart.y;
            if (Math.abs(dx) > 60 && Math.abs(dy) < 40) changeViewerBy(dx < 0 ? 1 : -1);
        }
        if (e.touches.length === 0) {
            state.viewerDistance = null;
            state.swipeStart = null;
            if (state.viewerPanStart) endViewerPan();
        } else if (e.touches.length === 1 && state.viewerScale > 1.05) {
            const touch = e.touches[0];
            startViewerPan(touch.clientX, touch.clientY);
        }
    }, {
        passive: true
    });
    el.viewerMedia.addEventListener('mouseleave', () => {
        if (state.viewerPanStart) endViewerPan();
    });
}

function bindEvents() {
    el.menuBtn.onclick = () => setSidebar(true);
    el.closeSidebarBtn.onclick = () => setSidebar(false);
    el.backdrop.onclick = () => setSidebar(false);
    el.desktopSidebarBtn.onclick = () => setDesktopSidebarExpanded(!state.desktopSidebarExpanded);
    el.showChildrenToggle.onchange = async (e) => {
        state.showChildren = !!e.target.checked;
        syncHash(true);
        await loadMedia({
            preserveScroll: false
        });
    };
    el.sortKeySelect.onchange = async (e) => {
        state.sortKey = e.target.value;
        syncHash(true);
        await loadMedia({
            preserveScroll: false
        });
    };
    el.sortDirSelect.onchange = async (e) => {
        state.sortDir = e.target.value;
        syncHash(true);
        await loadMedia({
            preserveScroll: false
        });
    };
    el.columnsRange.oninput = (e) => applyColumns(e.target.value);
    el.outputFormat.onchange = () => fillVideoCodecOptions();
    el.searchInput.addEventListener('input', debounce(() => {
        if (!el.viewer.open) loadMedia({
            preserveScroll: true
        });
    }, 240));
    el.backFromViewer.onclick = () => closeViewer(true);
    el.infoBtn.onclick = () => toggleInfo().catch(err => alert(err.message));
    el.convertBtn.onclick = () => openConvertDialog(true).catch(err => alert(err.message));
    el.transferBtn.onclick = () => transferCurrent().catch(err => {
        el.jobPanel.classList.add('hidden');
        alert(err.message);
    });
    el.deleteBtn.onclick = () => deleteCurrent().catch(err => alert(err.message));
    el.closeConvertBtn.onclick = (e) => {
        e.preventDefault();
        closeConvertDialog(true, true);
    };
    el.lanShareBtn.onclick = async () => {
        if (!state.config?.can_manage_lan_share) return;
        renderLanShareState();
        if (!el.lanShareDialog.open) el.lanShareDialog.showModal();
    };
    el.closeLanShareBtn.onclick = () => {
        if (el.lanShareDialog.open) el.lanShareDialog.close();
    };
    el.lanShareDialog.addEventListener('click', (e) => {
        if (e.target === el.lanShareDialog) el.lanShareDialog.close();
    });
    el.lanShareAll.onchange = () => {
        const disabled = !!el.lanShareAll.checked;
        for (const box of el.lanShareAlbumChecks.querySelectorAll('input[type="checkbox"]')) box.disabled = disabled;
    };
    el.copyLanShareUrlBtn.onclick = async () => {
        try {
            await navigator.clipboard.writeText(el.lanShareUrl.value || '');
        } catch (_) {}
    };
    el.saveLanShareBtn.onclick = async () => {
        const albumIds = Array.from(el.lanShareAlbumChecks.querySelectorAll('input[type="checkbox"]:checked')).map(x => x.dataset.albumId);
        state.lanShare = await fetchJson('/api/lan-share', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json'
            },
            body: JSON.stringify({
                enabled: el.lanShareEnabled.checked,
                all: el.lanShareAll.checked,
                album_ids: albumIds
            })
        });
        renderLanShareState();
    };
    el.convertDialog.addEventListener('click', (e) => {
        if (e.target === el.convertDialog) closeConvertDialog(true, true);
    });
    el.viewer.addEventListener('click', (e) => {
        if (e.target === el.viewer) closeViewer(true);
    });
    el.shareConvertedBtn.onclick = () => shareConverted().catch(err => alert(err.message));
    el.downloadConvertedBtn.onclick = () => downloadConverted();
    window.addEventListener('scroll', debounce(() => maybeIncreaseRenderLimit(), 60), {
        passive: true
    });
    window.addEventListener('resize', () => {
        if (isMobile()) setSidebar(false);
        else setDesktopSidebarExpanded(state.desktopSidebarExpanded);
    });
    document.addEventListener('keydown', (e) => {
        if (el.convertDialog.open && (e.key === 'Escape' || e.key === 'ArrowLeft')) {
            e.preventDefault();
            closeConvertDialog(true, true);
            return;
        }
        if (!el.viewer.open) return;
        if (e.key === 'Escape') {
            e.preventDefault();
            closeViewer(true);
            return;
        }
        if (!isMobile() && e.key === 'ArrowLeft') {
            e.preventDefault();
            changeViewerBy(-1);
        } else if (!isMobile() && e.key === 'ArrowRight') {
            e.preventDefault();
            changeViewerBy(1);
        }
    });
    window.addEventListener('hashchange', () => {
        if (state.routeLock) return;
        applyRouteFromHash().catch(err => alert(err.message));
    });
}

async function pollLoop() {
    await loadStatus();
    await loadMedia({
        preserveScroll: false
    });
    await restoreRouteDialogs();
    setInterval(async () => {
        await loadStatus();
        const genChanged = Number(state.status?.generated_at || 0) !== Number(state.lastGeneratedAt || 0);
        const countChanged = Number(state.status?.item_count || 0) !== Number(state.lastItemCount || 0);
        if (!genChanged && !countChanged) return;
        if (el.viewer.open || el.convertDialog.open) {
            state.pendingHomeRefresh = true;
            return;
        }
        if (!countChanged && state.status?.running) return;
        await loadMedia({
            preserveScroll: true
        });
        await restoreRouteDialogs();
    }, 3000);
}

(async function boot() {
    applyColumns(state.columns);
    bindEvents();
    bindPinchGrid();
    bindViewerGestures();
    if (!isMobile()) setDesktopSidebarExpanded(true);
    await loadConfig();
    await pollLoop();
})();