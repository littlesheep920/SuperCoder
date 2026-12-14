<script setup lang="ts">
/**
 * A lifecycle state badge.
 *
 * One component so the colours and labels cannot drift between the list, the
 * detail page, and the version timeline — the same state showing in two different
 * shades is a small thing that makes a console feel unreliable.
 */

import { computed } from "vue";
import { stateLabel } from "../domain/lifecycle";

const props = defineProps<{
  status: string | null | undefined;
  /** Compact variant for dense tables. */
  small?: boolean;
}>();

const label = computed(() => (props.status ? stateLabel(props.status) : "—"));
const slug = computed(() => props.status ?? "unknown");
</script>

<template>
  <span class="status-badge" :class="[slug, { small }]" :title="status ?? 'no status'">{{ label }}</span>
</template>

<style scoped>
.status-badge {
  display: inline-block;
  padding: 2px 9px;
  border-radius: 999px;
  font-size: 12px;
  line-height: 1.6;
  border: 1px solid transparent;
  white-space: nowrap;
}
.status-badge.small {
  padding: 0 7px;
  font-size: 11px;
}
.draft {
  background: var(--surface-3);
  border-color: var(--border-strong);
  color: var(--text-2);
}
.validating {
  background: var(--info-soft);
  border-color: rgba(29, 78, 216, 0.28);
  color: var(--info);
}
.pending_review {
  background: var(--warn-soft);
  border-color: rgba(146, 64, 14, 0.28);
  color: var(--warn);
}
.approved {
  background: var(--accent-soft);
  border-color: rgba(184, 83, 50, 0.32);
  color: var(--accent-text);
}
.published {
  background: var(--ok-soft);
  border-color: rgba(22, 101, 52, 0.3);
  color: var(--ok);
}
.deprecated {
  background: var(--warn-soft);
  border-color: rgba(146, 64, 14, 0.28);
  color: var(--warn);
}
.retired {
  background: var(--surface-3);
  border-color: var(--border-strong);
  color: var(--text-3);
}
.unknown {
  background: var(--surface-2);
  border-color: var(--border-subtle);
  color: var(--text-3);
}
</style>
