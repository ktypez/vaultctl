<script>
  import Icon from '../components/Icon.svelte';
  import { store } from '../lib/api.js';

  let { onlocked, toast } = $props();

  let rows = $state([]);
  let total = $state(0);
  let loading = $state(true);
  let onlyDenied = $state(false);

  const shown = $derived(onlyDenied ? rows.filter((r) => r.decision === 'deny') : rows);

  async function load() {
    loading = true;
    const res = await store.audit(200);
    loading = false;
    if (res.status === 401 || res.status === 403) { onlocked?.(); return; }
    if (res.ok) {
      rows = (res.data.entries || []).slice().reverse();
      total = res.data.total || rows.length;
    } else {
      toast?.(res.data?.error || 'Could not load activity', 'err');
    }
  }

  $effect(() => { load(); });

  function decisionBadge(d) {
    if (d === 'allow') return 'ok';
    if (d === 'deny') return 'danger';
    return '';
  }
</script>

<div class="page-head">
  <div class="grow">
    <h1>Activity</h1>
    <p>Store audit trail — never contains secret values. {total} record{total === 1 ? '' : 's'} total.</p>
  </div>
  <label class="seg">
    <button class:on={!onlyDenied} onclick={() => (onlyDenied = false)}>All</button>
    <button class:on={onlyDenied} onclick={() => (onlyDenied = true)}>Denied</button>
  </label>
  <button class="btn" onclick={load}><Icon name="refresh" size={16} /> Refresh</button>
</div>

<div class="card">
  <div class="card-body tight">
    {#if loading && rows.length === 0}
      <div class="center"><span class="spin"></span></div>
    {:else if shown.length === 0}
      <div class="empty">
        <Icon name="activity" size={34} class="icon" />
        <h3>No activity</h3>
        <p>{onlyDenied ? 'No denied events in the recent window.' : 'Nothing recorded yet.'}</p>
      </div>
    {:else}
      <table class="table">
        <thead>
          <tr><th>When</th><th>Action</th><th>Name</th><th>Decision</th><th>Reason</th><th>Remote</th></tr>
        </thead>
        <tbody>
          {#each shown as r, i (i)}
            <tr>
              <td class="small muted nowrap">{r.ts}</td>
              <td class="mono small">{r.action}</td>
              <td class="mono small">{r.name}</td>
              <td><span class="badge {decisionBadge(r.decision)}">{r.decision}</span></td>
              <td class="small muted">{r.reason}</td>
              <td class="small faint mono">{r.remote || '—'}</td>
            </tr>
          {/each}
        </tbody>
      </table>
    {/if}
  </div>
</div>
