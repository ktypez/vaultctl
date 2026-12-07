<script>
  import Icon from '../components/Icon.svelte';
  import GatewayConnect from '../components/GatewayConnect.svelte';
  import Modal from '../components/Modal.svelte';
  import { gateway } from '../lib/api.js';
  import { relTime, fmtTime, fmtCountdown } from '../lib/util.js';

  let {
    token = null,
    principal = null,
    health = null,
    connecting = false,
    onconnect,
    ondisconnect,
    onrefresh,
    toast,
  } = $props();

  let rows = $state([]);
  let loading = $state(false);
  let confirm = $state('');

  async function load() {
    if (!principal) { rows = []; return; }
    loading = true;
    const res = await gateway.principals();
    loading = false;
    if (res.status === 401) { ondisconnect?.(); toast?.('Gateway token rejected', 'err'); return; }
    if (res.status === 403) { rows = []; return; }
    if (res.ok) rows = res.data.principals || [];
    else toast?.(res.data?.error || 'Could not load principals', 'err');
  }

  function status(p) {
    if (p.revoked_at) return 'revoked';
    if (p.expires_at && p.expires_at <= Date.now() / 1000) return 'expired';
    return p.active ? 'active' : 'inactive';
  }

  async function revoke(name) {
    const res = await gateway.revoke(name);
    confirm = '';
    if (res.ok) { toast?.(`Revoked ${name}`, 'ok'); await load(); }
    else toast?.(res.data?.error || 'Could not revoke', 'err');
  }

  $effect(() => { if (principal) load(); });

  async function connect(t) {
    const err = await onconnect?.(t);
    if (!err) await load();
    return err ? { error: err } : {};
  }
</script>

<div class="page-head">
  <div class="grow">
    <h1>Principals</h1>
    <p>Identities allowed to talk to the gateway, with their tier and lifecycle.</p>
  </div>
  {#if principal}
    <button class="btn" onclick={load}><Icon name="refresh" size={16} /> Refresh</button>
  {/if}
</div>

{#if !principal}
  <div class="card">
    <div class="card-head"><div class="grow"><h2>Connect to the gateway</h2>
      <p>A trusted operator token is needed to list and revoke principals.</p></div></div>
    <div class="card-body">
      <GatewayConnect {token} {principal} {health} {connecting}
        onconnect={connect} {ondisconnect} {onrefresh} />
    </div>
  </div>
{:else}
  <div class="card">
    <div class="card-head">
      <h2>Known principals</h2>
      <div class="grow"></div>
      <span class="badge">{rows.length}</span>
    </div>
    <div class="card-body tight">
      {#if loading && rows.length === 0}
        <div class="center"><span class="spin"></span></div>
      {:else if rows.length === 0}
        <div class="empty">
          <Icon name="users" size={34} class="icon" />
          <h3>No principals</h3>
          <p>Enroll an identity from the operator CLI (<code>vaultgw enroll</code>);
            it will show up here.</p>
        </div>
      {:else}
        <table class="table">
          <thead>
            <tr><th>Principal</th><th>Kind</th><th>Tier</th><th>Status</th><th>Created</th><th style="text-align:right">Actions</th></tr>
          </thead>
          <tbody>
            {#each rows as p (p.id)}
              {@const st = status(p)}
              <tr>
                <td class="mono">{p.id}</td>
                <td><span class="badge">{p.kind}</span></td>
                <td><span class="badge accent">{p.tier}</span></td>
                <td>
                  {#if st === 'active'}<span class="badge ok"><span class="dot"></span>active</span>
                  {:else if st === 'revoked'}<span class="badge danger"><span class="dot"></span>revoked</span>
                  {:else if st === 'expired'}<span class="badge warn"><span class="dot"></span>expired</span>
                  {:else}<span class="badge"><span class="dot"></span>{st}</span>{/if}
                  {#if p.expires_at && st === 'active'}<div class="small faint">{fmtCountdown(p.expires_at)}</div>{/if}
                </td>
                <td class="small muted nowrap" title={fmtTime(p.created_at)}>{relTime(p.created_at)}</td>
                <td>
                  <div class="actions">
                    {#if st === 'active'}
                      <button class="btn sm danger" onclick={() => (confirm = p.id)}>
                        <Icon name="trash" size={14} /> Revoke
                      </button>
                    {:else}
                      <span class="small faint">—</span>
                    {/if}
                  </div>
                </td>
              </tr>
            {/each}
          </tbody>
        </table>
      {/if}
    </div>
  </div>
{/if}

{#if confirm}
  <Modal title="Revoke principal" onclose={() => (confirm = '')}>
    <p>Revoke <span class="mono">{confirm}</span> and purge every capability it could
      still use? The identity stops working immediately and cannot be undone.</p>
    {#snippet footer()}
      <button class="btn" onclick={() => (confirm = '')}>Cancel</button>
      <button class="btn danger" onclick={() => revoke(confirm)}>
        <Icon name="trash" size={16} /> Revoke
      </button>
    {/snippet}
  </Modal>
{/if}
