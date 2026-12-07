<script>
  import Icon from './Icon.svelte';

  let { toasts = [], ondismiss } = $props();

  const icons = { ok: 'check-circle', err: 'alert', info: 'info' };
</script>

<div class="toasts" aria-live="polite" aria-atomic="false">
  {#each toasts as t (t.id)}
    <div class="toast {t.kind || 'info'}" role="status">
      <Icon name={icons[t.kind] || 'info'} size={17} />
      <span class="grow">{t.msg}</span>
      <button class="btn ghost icon-only sm" onclick={() => ondismiss?.(t.id)} aria-label="Dismiss">
        <Icon name="x" size={14} />
      </button>
    </div>
  {/each}
</div>
