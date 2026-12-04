import { createRouter, createWebHistory } from 'vue-router'

import Overview from '@/views/Overview.vue'
import TakeoverView from '@/views/TakeoverView.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    { path: '/timeout-takeover', name: 'timeout-takeover', component: TakeoverView },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router
