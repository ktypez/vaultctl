<script>
  import { onMount } from 'svelte';
  import Icon from './Icon.svelte';

  let { title, onclose, wide = false, children, footer } = $props();
  let modalEl;

  onMount(() => {
    // Move focus into the dialog once mounted (first focusable control).
    const first = modalEl?.querySelector('input, select, textarea, button');
    first?.focus?.();
  });

  function onkeydown(e) {
    if (e.key === 'Escape') { e.stopPropagation(); onclose?.(); }
  }
</script>

<svelte:window onkeydown={onkeydown} />

<div class="overlay" role="presentation" onclick={(e) => { if (e.target === e.currentTarget) onclose?.(); }}>
  <div
    class="modal"
    class:wide
    role="dialog"
    aria-modal="true"
    aria-label={title}
    tabindex="-1"
    bind:this={modalEl}
  >
    <div class="modal-head">
      <h2>{title}</h2>
      <div class="grow"></div>
      <button class="btn ghost icon-only" onclick={() => onclose?.()} aria-label="Close">
        <Icon name="x" size={17} />
      </button>
    </div>
    <div class="modal-body">{@render children?.()}</div>
    {#if footer}
      <div class="modal-foot">{@render footer()}</div>
    {/if}
  </div>
</div>
