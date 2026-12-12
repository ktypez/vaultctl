<script>
  import { api } from '../lib/api.js';
  import { unlocked, csrf } from '../lib/stores.js';

  let password = $state('');
  let error = $state('');
  let loading = $state(false);
  let showPw = $state(false);

  async function submit() {
    error = '';
    loading = true;
    const r = await api('/api/unlock', 'POST', { password });
    loading = false;
    if (r.ok) {
      $csrf = r.data.csrf;
      $unlocked = true;
    } else {
      error = r.data?.error || 'Unlock failed';
    }
  }
</script>

<div class="auth">
  <div class="card auth-card">
    <div class="mono-mark" aria-hidden="true"><svg viewBox="0 0 64 64" fill="none" aria-hidden="true">
            <g transform="translate(32 32) rotate(-6)">
            <path d="M -16 -21 H 12 L 21 -12 V 16 A 5 5 0 0 1 16 21 H -16 A 5 5 0 0 1 -21 16 V -16 A 5 5 0 0 1 -16 -21 Z" fill="#C0A062"/>
            <path d="M -16 -21 H 12 L 21 -12 V 16 A 5 5 0 0 1 16 21 H -16 A 5 5 0 0 1 -21 16 V -16 A 5 5 0 0 1 -16 -21 Z" fill="none" stroke="#0B0A09" stroke-width="1.1" opacity=".18"/>
            <g fill="none" stroke="#0B0A09" stroke-width="4.2" stroke-linecap="butt" stroke-linejoin="miter" stroke-miterlimit="10">
            <path d="M -13 -12 L 0 13 L 13 -12"/>
            </g>
            <circle cx="0" cy="-5.2" r="4.0" fill="none" stroke="#0B0A09" stroke-width="2.6"/>
            <path d="M -2.1 -2.2 H 2.1 L 1.3 3.6 H -1.3 Z" fill="#0B0A09"/>
            </g>
          </svg></div>
    <div class="eyebrow"><span class="eyebrow-mark">✳</span> SECURE ACCESS / MASTER KEY</div>
    <h2>Unlock vault</h2>
    <p class="sub">Enter your master password to access your credentials.</p>
    <div class="field">
      <label for="unlockPassword">Master password</label>
      <div class="input-wrap">
        <input id="unlockPassword" class="input" type={showPw ? 'text' : 'password'} bind:value={password} autocomplete="current-password" placeholder="master password" onkeydown={(e) => { if (e.key === 'Enter') submit(); }} />
        <button type="button" class="pw" onclick={() => (showPw = !showPw)}>{showPw ? 'hide' : 'show'}</button>
      </div>
    </div>
    <button class="btn cta" disabled={loading} onclick={submit}>Unlock</button>
    {#if error}<div class="err-msg">{error}</div>{/if}
  </div>
</div>
