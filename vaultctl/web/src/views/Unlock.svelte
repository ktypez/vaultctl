<script>
  import Icon from '../components/Icon.svelte';
  import { store } from '../lib/api.js';
  import { onMount } from 'svelte';

  let { initialized = true, onsuccess } = $props();

  let password = $state('');
  let confirm = $state('');
  let busy = $state(false);
  let err = $state('');
  let show = $state(false);
  let pwEl;

  onMount(() => pwEl?.focus());

  const isSetup = $derived(!initialized);

  async function submit(e) {
    e.preventDefault();
    err = '';
    if (isSetup && password !== confirm) { err = 'Passwords do not match.'; return; }
    if (password.length < 8) { err = 'Use at least 8 characters.'; return; }
    busy = true;
    const res = isSetup
      ? await store.setup(password, confirm)
      : await store.unlock(password);
    busy = false;
    if (!res.ok) {
      err = res.data?.error || 'Could not complete that request.';
      return;
    }
    password = '';
    confirm = '';
    onsuccess?.(res.data?.csrf, isSetup);
  }
</script>

<div class="auth-wrap">
  <div class="auth-card">
    <div class="auth-brand">
      <div class="brand-mark">V</div>
      <h1>{isSetup ? 'Set up vaultctl' : 'Unlock the vault'}</h1>
      <p>
        {#if isSetup}
          Choose a master password. It derives the key that encrypts every
          entry, and is never stored — keep it safe, it cannot be recovered.
        {:else}
          Enter the master password to open an authenticated session.
        {/if}
      </p>
    </div>

    <div class="card">
      <div class="card-body">
        <form onsubmit={submit}>
          <div class="field">
            <label for="pw">Master password</label>
            <div class="input-row">
              <input id="pw" type={show ? 'text' : 'password'} bind:value={password} bind:this={pwEl}
                autocomplete={isSetup ? 'new-password' : 'current-password'} />
              <button type="button" class="btn icon-only" onclick={() => (show = !show)}
                aria-label={show ? 'Hide password' : 'Show password'}>
                <Icon name={show ? 'eye-off' : 'eye'} size={16} />
              </button>
            </div>
          </div>

          {#if isSetup}
            <div class="field">
              <label for="pw2">Confirm password</label>
              <input id="pw2" type={show ? 'text' : 'password'} bind:value={confirm}
                autocomplete="new-password" />
            </div>
          {/if}

          {#if err}
            <div class="callout danger" style="margin-bottom:14px">
              <Icon name="alert" /><span>{err}</span>
            </div>
          {/if}

          <button type="submit" class="btn primary block" disabled={busy || !password}>
            {#if busy}<span class="spin"></span>{:else}<Icon name={isSetup ? 'plus' : 'unlock'} size={16} />{/if}
            {isSetup ? 'Create vault' : 'Unlock'}
          </button>
        </form>
      </div>
    </div>

    <p class="small faint" style="text-align:center;margin-top:16px">
      The vault is zero-knowledge: the store only ever holds ciphertext.
    </p>
  </div>
</div>
