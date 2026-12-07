<script>
  import Icon from './Icon.svelte';

  let {
    token = null,
    principal = null,
    health = null,
    connecting = false,
    onconnect,
    ondisconnect,
    onrefresh,
  } = $props();

  let draft = $state('');
  let show = $state(false);
  let err = $state('');

  async function submit(e) {
    e.preventDefault();
    err = '';
    const t = draft.trim();
    if (!t) { err = 'Paste your trusted vct_… token first.'; return; }
    const res = await onconnect?.(t);
    if (res?.error) {
      err = res.error;
      return;
    }
    draft = '';
  }
</script>

{#if principal}
  <div class="callout ok">
    <Icon name="check-circle" />
    <div class="grow">
      <b>Connected</b> as <span class="mono">{principal.principal}</span>
      <div class="small muted" style="margin-top:3px">
        {principal.kind} · tier <b>{principal.tier}</b>
        {#if health}· store {health.store_unlocked ? 'unlocked' : 'locked'}{/if}
      </div>
    </div>
    <button class="btn sm" onclick={() => onrefresh?.()}>
      <Icon name="refresh" size={14} /> Refresh
    </button>
    <button class="btn sm danger" onclick={() => ondisconnect?.()}>Disconnect</button>
  </div>
{:else}
  <form onsubmit={submit}>
    <div class="field">
      <label for="gwtoken">Trusted operator token</label>
      <div class="input-row">
        <input
          id="gwtoken"
          type={show ? 'text' : 'password'}
          bind:value={draft}
          placeholder="vct_…"
          autocomplete="off"
          spellcheck="false"
          class="mono"
        />
        <button type="button" class="btn icon-only" onclick={() => (show = !show)}
          aria-label={show ? 'Hide token' : 'Show token'}>
          <Icon name={show ? 'eye-off' : 'eye'} size={16} />
        </button>
        <button type="submit" class="btn primary" disabled={connecting}>
          {#if connecting}<span class="spin"></span>{:else}<Icon name="link" size={15} />{/if}
          Connect
        </button>
      </div>
      {#if err}<span class="err">{err}</span>{/if}
      <span class="hint">
        Approvals and principals require a <b>trusted</b>-tier identity. Enrollment
        (<code>vaultgw enroll</code>) stays on the operator CLI and a real TTY; this
        token only grants the admin-plane routes.
      </span>
    </div>
  </form>
{/if}
