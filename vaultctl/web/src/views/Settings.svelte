<script>
  import Icon from '../components/Icon.svelte';
  import GatewayConnect from '../components/GatewayConnect.svelte';
  import { store } from '../lib/api.js';

  let {
    token = null,
    principal = null,
    health = null,
    connecting = false,
    onconnect,
    ondisconnect,
    onrefresh,
    onlock,
    toast,
  } = $props();

  let current = $state('');
  let next = $state('');
  let confirm = $state('');
  let busy = $state(false);

  async function changePassword(e) {
    e.preventDefault();
    if (next !== confirm) { toast?.('New passwords do not match', 'err'); return; }
    if (next.length < 8) { toast?.('Use at least 8 characters', 'err'); return; }
    busy = true;
    const res = await store.changePassword(current, next, confirm);
    busy = false;
    if (res.ok) {
      current = next = confirm = '';
      toast?.('Master password changed', 'ok');
    } else {
      toast?.(res.data?.error || 'Could not change the password', 'err');
    }
  }

  async function connect(t) {
    const err = await onconnect?.(t);
    return err ? { error: err } : {};
  }
</script>

<div class="page-head">
  <div class="grow">
    <h1>Settings</h1>
    <p>Master password, gateway connection and session control.</p>
  </div>
</div>

<div class="stack">
  <div class="card">
    <div class="card-head">
      <Icon name="key" />
      <div class="grow"><h2>Master password</h2>
        <p>Rotating the password re-encrypts every entry and revokes other sessions.</p></div>
    </div>
    <div class="card-body">
      <form onsubmit={changePassword} style="max-width:420px">
        <div class="field">
          <label for="cur">Current password</label>
          <input id="cur" type="password" bind:value={current} autocomplete="current-password" />
        </div>
        <div class="field">
          <label for="new">New password</label>
          <input id="new" type="password" bind:value={next} autocomplete="new-password" />
        </div>
        <div class="field">
          <label for="new2">Confirm new password</label>
          <input id="new2" type="password" bind:value={confirm} autocomplete="new-password" />
        </div>
        <button type="submit" class="btn primary" disabled={busy || !current || !next}>
          {#if busy}<span class="spin"></span>{:else}<Icon name="check" size={16} />{/if}
          Change password
        </button>
      </form>
    </div>
  </div>

  <div class="card">
    <div class="card-head">
      <Icon name="server" />
      <div class="grow"><h2>Gateway connection</h2>
        <p>Used by the Approvals and Principals views.</p></div>
      {#if health}
        <span class="badge {health.store_unlocked ? 'ok' : 'warn'}">
          <span class="dot"></span>store {health.store_unlocked ? 'unlocked' : 'locked'}
        </span>
      {/if}
    </div>
    <div class="card-body">
      <GatewayConnect {token} {principal} {health} {connecting}
        onconnect={connect} {ondisconnect} {onrefresh} />
    </div>
  </div>

  <div class="card">
    <div class="card-head">
      <Icon name="lock" />
      <div class="grow"><h2>Session</h2>
        <p>Locking clears the derived key from this browser session immediately.</p></div>
    </div>
    <div class="card-body">
      <button class="btn danger" onclick={() => onlock?.()}>
        <Icon name="lock" size={16} /> Lock now
      </button>
    </div>
  </div>

  <div class="card">
    <div class="card-head">
      <Icon name="info" />
      <div class="grow"><h2>About</h2>
        <p>Zero-knowledge store, thin enforcement gateway, plain HTTP API.</p></div>
    </div>
    <div class="card-body">
      <dl class="kv">
        <dt>Store API</dt><dd class="mono">/api/*</dd>
        <dt>Gateway admin</dt><dd class="mono">/gw/*</dd>
        <dt>Identity token</dt><dd class="mono">vct_… (Bearer)</dd>
        <dt>Capability token</dt><dd class="mono">vlt_… (minted, substituted at the proxy)</dd>
      </dl>
    </div>
  </div>
</div>
