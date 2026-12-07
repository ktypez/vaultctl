<script>
  import Icon from '../components/Icon.svelte';
  import GatewayConnect from '../components/GatewayConnect.svelte';
  import { gateway } from '../lib/api.js';
  import { relTime, fmtCountdown, fmtTime } from '../lib/util.js';

  let {
    token = null,
    principal = null,
    health = null,
    connecting = false,
    onconnect,
    ondisconnect,
    onrefresh,
    toast,
    oncount,
  } = $props();

  let rows = $state([]);
  let loading = $state(false);
  let busy = $state('');

  async function load() {
    if (!principal) { rows = []; oncount?.(0); return; }
    loading = true;
    const res = await gateway.pending();
    loading = false;
    if (res.status === 401) { ondisconnect?.(); toast?.('Gateway token rejected', 'err'); return; }
    if (res.status === 403) { rows = []; oncount?.(0); return; }
    if (res.ok) {
      rows = res.data.pending || [];
      oncount?.(rows.length);
    } else {
      toast?.(res.data?.error || 'Could not load approvals', 'err');
    }
  }

  async function decide(id, decision) {
    busy = id;
    const res = decision === 'allow' ? await gateway.approve(id) : await gateway.deny(id);
    busy = '';
    if (res.ok) {
      toast?.(decision === 'allow' ? 'Approved' : 'Denied', 'ok');
      await load();
    } else {
      toast?.(res.data?.error || 'Could not record the decision', 'err');
      await load();
    }
  }

  // Refresh when the connection changes, and poll gently while connected.
  $effect(() => {
    if (principal) load();
  });
  $effect(() => {
    if (!principal) return;
    const id = setInterval(load, 8000);
    return () => clearInterval(id);
  });

  async function connect(t) {
    const err = await onconnect?.(t);
    if (!err) await load();
    return err ? { error: err } : {};
  }
</script>

<div class="page-head">
  <div class="grow">
    <h1>Approvals</h1>
    <p>Held requests for entries marked <b>require approval</b>, waiting on a human decision.</p>
  </div>
  {#if principal}
    <button class="btn" onclick={load}><Icon name="refresh" size={16} /> Refresh</button>
  {/if}
</div>

{#if !principal}
  <div class="card">
    <div class="card-head"><div class="grow"><h2>Connect to the gateway</h2>
      <p>A trusted operator token is needed to read and decide approvals.</p></div></div>
    <div class="card-body">
      <GatewayConnect {token} {principal} {health} {connecting}
        onconnect={connect} {ondisconnect} {onrefresh} />
    </div>
  </div>
{:else}
  <div class="card">
    <div class="card-head">
      <h2>Pending</h2>
      {#if rows.length}<span class="badge warn">{rows.length} waiting</span>{/if}
      <div class="grow"></div>
    </div>
    <div class="card-body tight">
      {#if loading && rows.length === 0}
        <div class="center"><span class="spin"></span></div>
      {:else if rows.length === 0}
        <div class="empty">
          <Icon name="check-circle" size={34} class="icon" />
          <h3>Nothing waiting</h3>
          <p>Held requests appear here the moment an agent tries to use an
            approval-gated entry.</p>
        </div>
      {:else}
        <table class="table">
          <thead>
            <tr><th>Entry</th><th>Principal</th><th>Request</th><th>Age</th><th style="text-align:right">Decision</th></tr>
          </thead>
          <tbody>
            {#each rows as r (r.id)}
              <tr>
                <td>
                  <div class="entry-name">{r.entry_name}</div>
                  <div class="small faint" title={fmtTime(r.expires_at)}>{fmtCountdown(r.expires_at)}</div>
                </td>
                <td class="mono small">{r.principal_id}</td>
                <td>
                  <div class="mono small">{r.method || '?'} {r.host || ''}{r.path || ''}</div>
                </td>
                <td class="small muted nowrap">{relTime(r.created_at)}</td>
                <td>
                  <div class="actions">
                    <button class="btn sm" disabled={busy === r.id} onclick={() => decide(r.id, 'deny')}>
                      <Icon name="x" size={14} /> Deny
                    </button>
                    <button class="btn sm primary" disabled={busy === r.id} onclick={() => decide(r.id, 'allow')}>
                      <Icon name="check" size={14} /> Approve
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
{/if}
