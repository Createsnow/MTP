<template>
  <div class="page__head">
    <!-- 页面说明收进标题旁的问号，鼠标移到时显示 -->
    <h2 class="page__title">
      {{ title }}
      <HelpTip v-if="desc" :content="desc" placement="bottom-start" />
    </h2>
    <div class="page__actions">
      <!-- 页面登记了刷新（usePageRefresh）时：静默重新取数，保留筛选、页码与选中项 -->
      <el-button v-if="refresh" :loading="refresh.running.value" @click="refresh.run()">
        <el-icon v-if="!refresh.running.value"><Refresh /></el-icon><span>{{ t("common.refresh") }}</span>
      </el-button>
      <slot />
    </div>
  </div>
</template>

<script setup lang="ts">
import { useI18n } from "vue-i18n";
import HelpTip from "./HelpTip.vue";
import { usePageRefreshOf } from "@/composables/usePageRefresh";

defineProps<{ title: string; desc?: string }>();

const { t } = useI18n();
const refresh = usePageRefreshOf();
</script>
