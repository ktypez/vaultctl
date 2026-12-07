<script>
  import Icon from '../components/Icon.svelte';
  import Modal from '../components/Modal.svelte';
  import { store } from '../lib/api.js';
  import { TIERS, validName, NAME_HINT, copyText } from '../lib/util.js';

  let {
    entries = [],
    meta = {},
    loading = false,
    onchanged,
    onlocked,
    toast,
  } = $props();

  let search = $state('');
  let revealed = $state({});   // name -> value (only while revealed)
  let busy = $state('');       // name currently doing a fetch

  // modal state
  let modalOpen = $state(false);
  let mode = $state('add');    // 'add' | 'edit'
  let editName = $state('');
  let fName = $state('');
  let fValue = $state('');
  let fHost = $state('');
  let fTier = $state('agent');
  let fApproval = $state(false);

  const filtered = $derived(
    search.trim()
      ? entries.filter((n) => {
          const q = search.trim().toLowerCase();
          return n.toLowerCase().includes(q) || (revealed[n] || '').toLowerCase().includes(q);
        })
      : entries
  );

  function effectiveTier(name) {
    return (meta[name]?.tier_min) || 'agent';
  }

  function handleAuth(res) {
    if (res.status === 401 || res.status === 403) { onlocked?.(); return true; }
    return false;
  }

  async function reveal(name) {
    if (revealed[name] !== undefined) {
      const copy = { ...revealed };
      delete copy[name];
      revealed = copy;
      return;
    }
    busy = name;
    const res = await store.entry(name);
    busy = '';
    if (handleAuth(res)) return;
    if (res.ok) {
      revealed = { ...revealed, [name]: res.data.value };
    } else {
      toast?.(res.data?.error || 'Could not read the value', 'err');
    }
  }

  async function copy(name) {
    let value = revealed[name];
    if (value === undefined) {
      busy = name;
      const res = await store.entry(name);
      busy = '';
      if (handleAuth(res)) return;
      if (!res.ok) { toast?.(res.data?.error || 'Could not read the value', 'err'); return; }
      value = res.data.value;
    }
    const ok = await copyText(value);
    toast?.(ok ? 'Copied' : 'Copy failed', ok ? 'ok' : 'err');
  }

  function openAdd() {
    mode = 'add';
    editName = '';
    fName = '';
    fValue = '';
    fHost = '';
    fTier = 'agent';
    fApproval = false;
    modalOpen = true;
  }

  function openEdit(name) {
    mode = 'edit';
    editName = name;
    fName = name;
    fValue = '';
    fHost = meta[name]?.host || '';
    fTier = meta[name]?.tier_min || 'agent';
    fApproval = !!meta[name]?.needs_approval;
    modalOpen = true;
  }

  function closeModal() { modalOpen = false; }

  async function save() {
    const name = fName.trim();
    if (mode === 'add') {
      if (!validName(name)) { toast?.('Name: ' + NAME_HINT, 'err'); return; }
      if (fValue === '') { toast?.('A value is required', 'err'); return; }
    }
    const fields = { host: fHost.trim(), tier_min: fTier, needs_approval: fApproval };
    const res = mode === 'edit'
      ? (fValue === ''
          ? await store.patchEntry(editName, fields)
          : await store.putEntry({ name: editName, value: fValue, ...fields }))
      : await store.putEntry({ name, value: fValue, ...fields });
    if (handleAuth(res)) return;
    if (res.ok) {
      // Keep an already-revealed value in step with the new one.
      if (mode === 'edit' && fValue !== '') revealed = { ...revealed, [editName]: fValue };
      closeModal();
      toast?.(mode === 'edit' ? 'Entry updated' : 'Entry created', 'ok');
      await onchanged?.();
    } else {
      toast?.(res.data?.error || 'Could not save', 'err');
    }
  }

  let confirmDelete = $state('');
  async function doDelete(name) {
    const res = await store.deleteEntry(name);
    confirmDelete = '';
    if (handleAuth(res)) return;
    if (res.ok) {
      const copy = { ...revealed };
      delete copy[name];
      revealed = copy;
      toast?.('Entry deleted', 'ok');
      await onchanged?.();
    } else {
      toast?.(res.data?.error || 'Could not delete', 'err');
    }
  }
</script>

<div class="page-head">
  <div class="grow">
    <h1>Vault</h1>
    <p>{entries.length} {entries.length === 1 ? 'entry' : 'entries'} · gateway access metadata is stored beside each secret</p>
  </div>
  <button class="btn primary" onclick={openAdd}><Icon name="plus" size={16} /> Add entry</button>
</div>

<div class="card">
  <div class="card-head">
    <div class="input-row grow" style="max-width:380px">
      <input type="search" placeholder="Search name or revealed value…" bind:value={search} />
    </div>
    <button class="btn icon-only" onclick={() => onchanged?.()} aria-label="Refresh" title="Refresh">
      <Icon name="refresh" size={16} />
    </button>
  </div>

  <div class="card-body tight">
    {#if loading}
      <div class="center"><span class="spin"></span></div>
    {:else if filtered.length === 0}
      <div class="empty">
        <Icon name="key" size={34} class="icon" />
        {#if entries.length === 0}
          <h3>No entries yet</h3>
          <p>Add a credential to get started, then pin the host a gateway request must match.</p>
          <button class="btn primary" onclick={openAdd}><Icon name="plus" size={16} /> Add entry</button>
        {:else}
          <h3>No matches</h3>
          <p>Nothing here matches “{search}”.</p>
        {/if}
      </div>
    {:else}
      <table class="table">
        <thead>
          <tr>
            <th>Name</th>
            <th>Gateway access</th>
            <th style="text-align:right">Actions</th>
          </tr>
        </thead>
        <tbody>
          {#each filtered as name (name)}
            <tr>
              <td>
                <div class="entry-name">{name}</div>
                {#if revealed[name] !== undefined}
                  <div class="entry-value">{revealed[name]}</div>
                {/if}
              </td>
              <td>
                <div class="meta-row">
                  {#if meta[name]?.host}
                    <span class="badge mono"><Icon name="link" size={12} />{meta[name].host}</span>
                  {:else}
                    <span class="badge warn"><Icon name="alert" size={12} />no host pin</span>
                  {/if}
                  <span class="badge accent">≥ {effectiveTier(name)}</span>
                  {#if meta[name]?.needs_approval}
                    <span class="badge info"><Icon name="shield" size={12} />approval</span>
                  {/if}
                </div>
              </td>
              <td>
                <div class="actions">
                  <button class="btn sm icon-only" onclick={() => reveal(name)} disabled={busy === name}
                    aria-label={revealed[name] !== undefined ? 'Hide value' : 'Reveal value'}
                    title={revealed[name] !== undefined ? 'Hide' : 'Reveal'}>
                    {#if busy === name}<span class="spin" style="width:14px;height:14px"></span>{:else}
                      <Icon name={revealed[name] !== undefined ? 'eye-off' : 'eye'} size={15} />
                    {/if}
                  </button>
                  <button class="btn sm icon-only" onclick={() => copy(name)} aria-label="Copy value" title="Copy">
                    <Icon name="copy" size={15} />
                  </button>
                  <button class="btn sm icon-only" onclick={() => openEdit(name)} aria-label="Edit entry" title="Edit">
                    <Icon name="pencil" size={15} />
                  </button>
                  <button class="btn sm icon-only danger" onclick={() => (confirmDelete = name)} aria-label="Delete entry" title="Delete">
                    <Icon name="trash" size={15} />
                  </button>
                </div>
              </td>
            </tr>
          {/each}
        </tbody>
      </table>
    {/if}
  </div>
</div>

{#if modalOpen}
  <Modal title={mode === 'edit' ? 'Edit entry' : 'Add entry'} onclose={closeModal}>
    <div class="field">
      <label for="e-name">Name</label>
      <input id="e-name" bind:value={fName} disabled={mode === 'edit'} class="mono"
        placeholder="stripe-prod-key" spellcheck="false" />
      {#if mode === 'add'}<span class="hint">{NAME_HINT}</span>{/if}
    </div>

    <div class="field">
      <label for="e-value">Value</label>
      <textarea id="e-value" bind:value={fValue} class="mono" spellcheck="false"
        placeholder={mode === 'edit' ? 'Leave blank to keep the current value' : 'sk_live_…'}></textarea>
      {#if mode === 'edit'}
        <span class="hint">Only fill this in to rotate the secret.</span>
      {/if}
    </div>

    <hr class="divider" />
    <p class="small muted" style="margin-bottom:12px">Gateway access metadata</p>

    <div class="field">
      <label for="e-host">Allowed host(s)</label>
      <input id="e-host" bind:value={fHost} class="mono" spellcheck="false"
        placeholder="api.stripe.com, *.example.com" />
      <span class="hint">
        Comma-separated; a leading <code>*.</code> covers subdomains. Leave empty to
        keep the entry unreachable through the proxy (default-deny).
      </span>
    </div>

    <div class="field">
      <label for="e-tier">Minimum tier</label>
      <select id="e-tier" bind:value={fTier}>
        {#each TIERS as t}<option value={t}>{t}</option>{/each}
      </select>
      <span class="hint">A principal may use the entry only at or above this tier.</span>
    </div>

    <label class="check">
      <input type="checkbox" bind:checked={fApproval} />
      <span class="check-text">
        <b>Require human approval</b>
        <span>Each held use must be approved in the console before the value is substituted.</span>
      </span>
    </label>

    {#snippet footer()}
      <button class="btn" onclick={closeModal}>Cancel</button>
      <button class="btn primary" onclick={save}>
        <Icon name="check" size={16} /> {mode === 'edit' ? 'Save changes' : 'Create entry'}
      </button>
    {/snippet}
  </Modal>
{/if}

{#if confirmDelete}
  <Modal title="Delete entry" onclose={() => (confirmDelete = '')}>
    <p>Delete <span class="mono">{confirmDelete}</span>? This cannot be undone and the
      gateway will refuse any placeholder minted for it.</p>
    {#snippet footer()}
      <button class="btn" onclick={() => (confirmDelete = '')}>Cancel</button>
      <button class="btn danger" onclick={() => doDelete(confirmDelete)}>
        <Icon name="trash" size={16} /> Delete
      </button>
    {/snippet}
  </Modal>
{/if}
