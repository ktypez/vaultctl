<script>
  import { onMount } from 'svelte';
  import Icon from './components/Icon.svelte';
  import Toasts from './components/Toasts.svelte';
  import Unlock from './views/Unlock.svelte';
  import Entries from './views/Entries.svelte';
  import Approvals from './views/Approvals.svelte';
  import Principals from './views/Principals.svelte';
  import Activity from './views/Activity.svelte';
  import Settings from './views/Settings.svelte';
  import {
    store, gateway,
    setCsrf, clearCsrf, getCsrf,
    getGatewayToken, setGatewayToken, clearGatewayToken,
  } from './lib/api.js';
  import { initialTheme, applyTheme, saveTheme } from './lib/theme.js';

  // ── theme ────────────────────────────────────────────────────────────────
  let theme = $state(initialTheme());
  function toggleTheme() {
    theme = theme === 'dark' ? 'light' : 'dark';
    applyTheme(theme);
    saveTheme(theme);
  }

  // ── boot / auth ──────────────────────────────────────────────────────────
  let booting = $state(true);
  let initialized = $state(true);
  let authed = $state(false);
  let route = $state('vault');

  let entries = $state([]);
  let meta = $state({});
  let loadingEntries = $state(false);

  // ── gateway connection ───────────────────────────────────────────────────
  let gwToken = $state(getGatewayToken());
  let gwPrincipal = $state(null);
  let gwHealth = $state(null);
  let gwConnecting = $state(false);
  let pendingCount = $state(0);

  // ── toasts ───────────────────────────────────────────────────────────────
  let toasts = $state([]);
  let toastSeq = 0;
  function toast(msg, kind = 'info') {
    const id = ++toastSeq;
    toasts = [...toasts, { id, msg, kind }];
    setTimeout(() => dismiss(id), kind === 'err' ? 6000 : 3200);
  }
  function dismiss(id) { toasts = toasts.filter((t) => t.id !== id); }

  // ── mobile nav ───────────────────────────────────────────────────────────
  let navOpen = $state(false);

  async function loadEntries() {
    loadingEntries = true;
    const res = await store.entries();
    loadingEntries = false;
    if (res.status === 401 || res.status === 403) { forceLock(); return; }
    if (res.ok) {
      entries = res.data.entries || [];
      meta = res.data.meta || {};
    } else {
      toast(res.data?.error || 'Could not load entries', 'err');
    }
  }

  function onAuthed(csrf, isSetup) {
    setCsrf(csrf);
    authed = true;
    booting = false;
    toast(isSetup ? 'Vault created' : 'Unlocked', 'ok');
    loadEntries();
  }

  // Local reset when the session is gone or the user locks.
  function forceLock() {
    clearCsrf();
    authed = false;
    entries = [];
    meta = {};
    pendingCount = 0;
    route = 'vault';
  }

  async function lock() {
    await store.lock();
    forceLock();
    toast('Locked', 'ok');
  }

  // ── gateway connection helpers ───────────────────────────────────────────
  async function refreshGateway() {
    const h = await gateway.health();
    if (h.ok) gwHealth = h.data;
    const res = await gateway.whoami();
    if (res.status === 401 || res.status === 403) { disconnectGateway(false); return; }
    if (res.ok) gwPrincipal = res.data;
  }

  async function connectGateway(token) {
    gwConnecting = true;
    setGatewayToken(token);
    gwToken = getGatewayToken();
    const res = await gateway.whoami();
    gwConnecting = false;
    if (res.status === 401 || !res.ok) {
      clearGatewayToken();
      gwToken = null;
      gwPrincipal = null;
      return 'Token rejected — check it is a current vct_… identity token.';
    }
    if (res.data.tier !== 'trusted') {
      clearGatewayToken();
      gwToken = null;
      gwPrincipal = null;
      return `That identity is tier “${res.data.tier}”; approvals need a trusted token.`;
    }
    gwPrincipal = res.data;
    await refreshGateway();
    return null;
  }

  function disconnectGateway(notify = true) {
    clearGatewayToken();
    gwToken = null;
    gwPrincipal = null;
    pendingCount = 0;
    if (notify) toast('Disconnected from gateway', 'info');
  }

  // ── bootstrap ────────────────────────────────────────────────────────────
  onMount(async () => {
    applyTheme(theme);
    const res = await store.status();
    initialized = res.ok ? !!res.data.initialized : true;
    authed = res.ok ? !!res.data.unlocked : false;
    // A still-valid session re-hands its CSRF token so a reload keeps working.
    if (authed && res.data?.csrf) setCsrf(res.data.csrf);
    booting = false;
    if (authed) {
      await loadEntries();
      if (gwToken) await connectGateway(gwToken);
    }
  });

  const NAV = [
    { id: 'vault', label: 'Vault', icon: 'key', group: 'Store' },
    { id: 'approvals', label: 'Approvals', icon: 'inbox', group: 'Gateway', gw: true },
    { id: 'principals', label: 'Principals', icon: 'users', group: 'Gateway', gw: true },
    { id: 'activity', label: 'Activity', icon: 'activity', group: 'System' },
    { id: 'settings', label: 'Settings', icon: 'settings', group: 'System' },
  ];

  // Group nav entries without losing order.
  const navGroups = $derived.by(() => {
    const out = [];
    for (const item of NAV) {
      let g = out.find((x) => x.name === item.group);
      if (!g) { g = { name: item.group, items: [] }; out.push(g); }
      g.items.push(item);
    }
    return out;
  });

  const TITLES = {
    vault: 'Vault', approvals: 'Approvals', principals: 'Principals',
    activity: 'Activity', settings: 'Settings',
  };
</script>

{#if booting}
  <div class="center" style="min-height:100vh"><span class="spin"></span></div>
{:else if !authed}
  <Unlock {initialized} onsuccess={onAuthed} />
  <Toasts {toasts} ondismiss={dismiss} />
{:else}
  <div class="app">
    {#if navOpen}<button class="scrim" aria-label="Close navigation" onclick={() => (navOpen = false)}></button>{/if}

    <aside class="sidebar" class:open={navOpen}>
      <div class="brand">
        <div class="brand-mark">V</div>
        <div>
          <div class="brand-name">vaultctl</div>
          <div class="brand-sub">credentials console</div>
        </div>
      </div>

      <nav class="nav">
        {#each navGroups as group (group.name)}
          <div class="nav-group">{group.name}</div>
          {#each group.items as item (item.id)}
            <button class="nav-item" class:active={route === item.id}
              onclick={() => { route = item.id; navOpen = false; }}>
              <Icon name={item.icon} class="icon" />
              <span>{item.label}</span>
              {#if item.gw && !gwPrincipal}
                <span class="count" title="Not connected">!</span>
              {:else if item.id === 'vault'}
                <span class="count">{entries.length}</span>
              {:else if item.id === 'approvals' && gwPrincipal && pendingCount > 0}
                <span class="count">{pendingCount}</span>
              {/if}
            </button>
          {/each}
        {/each}
      </nav>

      <div class="sidebar-foot">
        <div class="row small muted">
          <span class="badge {gwPrincipal ? 'ok' : ''}">
            <span class="dot"></span>{gwPrincipal ? 'gateway linked' : 'gateway not linked'}
          </span>
        </div>
      </div>
    </aside>

    <div class="main">
      <header class="topbar">
        <button class="btn ghost icon-only menu-btn" onclick={() => (navOpen = true)} aria-label="Open navigation">
          <Icon name="menu" />
        </button>
        <span class="topbar-title">{TITLES[route]}</span>
        <div class="spacer"></div>
        <button class="btn ghost icon-only" onclick={toggleTheme}
          aria-label="Toggle theme" title="Toggle theme">
          <Icon name={theme === 'dark' ? 'sun' : 'moon'} size={17} />
        </button>
        <button class="btn ghost" onclick={lock} title="Lock the vault">
          <Icon name="lock" size={15} /> Lock
        </button>
      </header>

      <main class="content">
        {#if route === 'vault'}
          <Entries {entries} {meta} loading={loadingEntries}
            onchanged={loadEntries} onlocked={forceLock} {toast} />
        {:else if route === 'approvals'}
          <Approvals token={gwToken} principal={gwPrincipal} health={gwHealth}
            connecting={gwConnecting} onconnect={connectGateway}
            ondisconnect={disconnectGateway} onrefresh={refreshGateway}
            oncount={(n) => (pendingCount = n)} {toast} />
        {:else if route === 'principals'}
          <Principals token={gwToken} principal={gwPrincipal} health={gwHealth}
            connecting={gwConnecting} onconnect={connectGateway}
            ondisconnect={disconnectGateway} onrefresh={refreshGateway} {toast} />
        {:else if route === 'activity'}
          <Activity onlocked={forceLock} {toast} />
        {:else if route === 'settings'}
          <Settings token={gwToken} principal={gwPrincipal} health={gwHealth}
            connecting={gwConnecting} onconnect={connectGateway}
            ondisconnect={disconnectGateway} onrefresh={refreshGateway}
            onlock={lock} {toast} />
        {/if}
      </main>
    </div>
  </div>

  <Toasts {toasts} ondismiss={dismiss} />
{/if}
