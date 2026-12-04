<template>
  <section class="page" data-module="timeout-takeover">
    <header class="page-head">
      <div>
        <h2>超时回收接管</h2>
        <p class="page-desc">
          为死信队列建立待接续查询单，按冻结快照逐页领取待接管回收记录；
          同分钟录入也稳定分页，重复领取回显原受理，恢复后按原回收号补报派单号。
        </p>
      </div>
    </header>

    <!-- 第一步：建立待接续查询单 -->
    <article class="panel">
      <h3>① 建立待接续查询单</h3>
      <form class="filter-bar" @submit.prevent="submitTicket">
        <label class="filter-item">
          <span>租约编号</span>
          <input v-model="ticketFilters.租约编号" data-testid="ticket-filter-租约编号" placeholder="按原回收编号筛选" />
        </label>
        <label class="filter-item">
          <span>回收时间</span>
          <input v-model="ticketFilters.回收时间" data-testid="ticket-filter-回收时间" placeholder="按回收时间筛选" />
        </label>
        <label class="filter-item">
          <span>负责人</span>
          <input v-model="ticketFilters.负责人" data-testid="ticket-filter-负责人" placeholder="按负责人筛选" />
        </label>
        <button class="btn primary" data-testid="create-ticket" type="submit" :disabled="loading">
          {{ loading ? '处理中…' : '建立查询单' }}
        </button>
      </form>
      <p v-if="ticket" class="hint" data-testid="ticket-summary">
        查询单 {{ ticket.查询单号 }} 已固化 {{ ticket.快照条数 }} 条待接管记录，翻页与派工不会改变快照次序。
      </p>
    </article>

    <!-- 第二步：按查询单快照分页领取 -->
    <article v-if="ticket" class="panel">
      <h3>② 按查询单领取（{{ ticket.查询单号 }}）</h3>
      <div class="table-scroll">
        <table class="data-table">
          <thead>
            <tr>
              <th>回收记录</th>
              <th>关联回收号</th>
              <th>回收时间</th>
              <th>回收待办状态</th>
              <th>接管去向</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in pageItems" :key="String(row.id)" :data-testid="`ticket-row-${row.id}`" :data-claimed="String(row.已领取)">
              <td>{{ row.id }}</td>
              <td>{{ row.租约编号 }}</td>
              <td>{{ row.回收时间 }}</td>
              <td>{{ row.status }}</td>
              <td>
                <template v-if="row.已领取 && row.接管受理">
                  <div>{{ row.接管受理.执行器编号 }} · {{ row.接管受理.接管状态 }}</div>
                  <div class="hint">受理 {{ row.接管受理.受理编号 }}<template v-if="row.接管受理.派单号"> · 派单 {{ row.接管受理.派单号 }}</template></div>
                </template>
                <span v-else class="hint">待接管</span>
              </td>
              <td class="row-actions">
                <button v-if="!row.已领取" class="link" type="button" data-testid="open-claim" @click="openClaim(row)">
                  接管领取
                </button>
                <template v-else>
                  <span class="hint">已领走</span>
                  <button
                    v-if="!row.接管受理?.派单号"
                    class="link"
                    type="button"
                    data-testid="open-dispatch"
                    @click="openDispatch(row)"
                  >
                    补报派单号
                  </button>
                </template>
              </td>
            </tr>
            <tr v-if="!pageItems.length">
              <td colspan="6" class="empty-state">本页暂无记录</td>
            </tr>
          </tbody>
        </table>
      </div>
      <div class="pager">
        <button class="btn" type="button" data-testid="prev-page" :disabled="cursor === 0 || loading" @click="goPrev">
          上一页
        </button>
        <span class="hint" data-testid="page-cursor">游标 {{ cursor }} / 快照 {{ ticket.快照条数 }}</span>
        <button class="btn" type="button" data-testid="next-page" :disabled="pageResult?.next_cursor === null || loading" @click="goNext">
          下一页
        </button>
      </div>
    </article>

    <!-- 第三步：已领记录按原回收号追踪 -->
    <article class="panel">
      <h3>③ 已领记录追踪</h3>
      <form class="filter-bar" @submit.prevent="searchClaims">
        <label class="filter-item">
          <span>关联回收号</span>
          <input v-model="claimQuery.recovery_no" data-testid="claim-filter-recovery" placeholder="如 L9" />
        </label>
        <label class="filter-item">
          <span>执行器编号</span>
          <input v-model="claimQuery.executor" data-testid="claim-filter-executor" placeholder="按执行器筛选" />
        </label>
        <button class="btn" data-testid="query-claims" type="submit">查询已领记录</button>
      </form>
      <div class="table-scroll">
        <table class="data-table">
          <thead>
            <tr>
              <th>受理编号</th>
              <th>关联回收号</th>
              <th>执行器编号</th>
              <th>接管状态</th>
              <th>实际派单号</th>
              <th>来源查询单</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="claim in claims" :key="String(claim.id)" :data-testid="`claim-row-${claim.id}`">
              <td>{{ claim.受理编号 }}</td>
              <td>{{ claim.关联回收号 }}</td>
              <td>{{ claim.执行器编号 }}</td>
              <td>{{ claim.接管状态 }}</td>
              <td>{{ claim.派单号 || '待补报' }}</td>
              <td>{{ claim.查询单号 }}</td>
            </tr>
            <tr v-if="!claims.length">
              <td colspan="6" class="empty-state">暂无已领记录</td>
            </tr>
          </tbody>
        </table>
      </div>
    </article>

    <!-- 领取弹窗 -->
    <div v-if="claimTarget" class="modal-backdrop" data-testid="claim-modal">
      <form class="modal" @submit.prevent="submitClaim">
        <h3>接管领取 · 回收号 {{ claimTarget.租约编号 }}</h3>
        <label class="create-field">
          <span>执行器编号</span>
          <input v-model="claimForm.executor" data-testid="claim-executor" required placeholder="如 WORKER-B" />
        </label>
        <label class="create-field">
          <span>备注</span>
          <input v-model="claimForm.remark" data-testid="claim-remark" placeholder="离线领取等说明" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="claimTarget = null">取消</button>
          <button class="btn primary" data-testid="submit-claim" type="submit" :disabled="loading">确认领取</button>
        </div>
      </form>
    </div>

    <!-- 补报派单号弹窗 -->
    <div v-if="dispatchTarget" class="modal-backdrop" data-testid="dispatch-modal">
      <form class="modal" @submit.prevent="submitDispatch">
        <h3>补报派单号 · 回收号 {{ dispatchTarget.租约编号 }}</h3>
        <label class="create-field">
          <span>实际派单号</span>
          <input v-model="dispatchNo" data-testid="dispatch-no" required placeholder="如 DISP-9009" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="dispatchTarget = null">取消</button>
          <button class="btn primary" data-testid="submit-dispatch" type="submit" :disabled="loading">确认补报</button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span data-testid="takeover-total">已领记录 {{ claims.length }} 条</span>
      <span v-if="notice" class="ok-text" data-testid="notice">{{ notice }}</span>
      <span v-if="errorMessage" class="error-text" data-testid="error">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

import {
  claimRecord,
  createTicket,
  fetchTicketPage,
  listClaims,
  reportDispatch,
} from '@/api/takeover'
import type {
  ClaimResult,
  TakeoverClaim,
  TakeoverTicket,
  TicketPageItem,
  TicketPageResult,
} from '@/api/takeover'

const PAGE_SIZE = 2

const loading = ref(false)
const errorMessage = ref('')
const notice = ref('')

const ticketFilters = ref<Record<string, string>>({ 租约编号: '', 回收时间: '', 负责人: '' })
const ticket = ref<TakeoverTicket | null>(null)
const pageResult = ref<TicketPageResult | null>(null)
const pageItems = ref<TicketPageItem[]>([])
const cursor = ref(0)
const cursorStack = ref<number[]>([])

const claimQuery = ref<Record<string, string>>({ recovery_no: '', executor: '' })
const claims = ref<TakeoverClaim[]>([])

const claimTarget = ref<TicketPageItem | null>(null)
const claimForm = ref<{ executor: string; remark: string }>({ executor: '', remark: '' })
const dispatchTarget = ref<TicketPageItem | null>(null)
const dispatchNo = ref('')

function compact(values: Record<string, string>): Record<string, string> {
  return Object.fromEntries(Object.entries(values).filter(([, value]) => value.trim()))
}

async function loadPage() {
  if (!ticket.value) return
  loading.value = true
  errorMessage.value = ''
  try {
    const result = await fetchTicketPage(ticket.value.id, cursor.value, PAGE_SIZE)
    pageResult.value = result
    pageItems.value = result.items
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '查询单读取失败'
  } finally {
    loading.value = false
  }
}

async function submitTicket() {
  loading.value = true
  errorMessage.value = ''
  notice.value = ''
  try {
    const result = await createTicket(compact(ticketFilters.value))
    ticket.value = result.ticket
    cursor.value = 0
    cursorStack.value = []
    await loadPage()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '查询单建立失败'
  } finally {
    loading.value = false
  }
}

function goNext() {
  if (pageResult.value?.next_cursor === null || pageResult.value?.next_cursor === undefined) return
  cursorStack.value.push(cursor.value)
  cursor.value = pageResult.value.next_cursor
  void loadPage()
}

function goPrev() {
  const previous = cursorStack.value.pop()
  if (previous === undefined) return
  cursor.value = previous
  void loadPage()
}

function openClaim(row: TicketPageItem) {
  claimTarget.value = row
  claimForm.value = { executor: '', remark: '' }
  errorMessage.value = ''
}

async function submitClaim() {
  if (!ticket.value || !claimTarget.value) return
  loading.value = true
  errorMessage.value = ''
  try {
    const result: ClaimResult = await claimRecord(
      ticket.value.id,
      Number(claimTarget.value.id),
      claimForm.value.executor.trim(),
      claimForm.value.remark.trim(),
    )
    notice.value = result.created ? result.message : `重复领取：${result.message}`
    claimTarget.value = null
    await Promise.all([loadPage(), searchClaims()])
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '接管领取失败'
  } finally {
    loading.value = false
  }
}

function openDispatch(row: TicketPageItem) {
  dispatchTarget.value = row
  dispatchNo.value = ''
  errorMessage.value = ''
}

async function submitDispatch() {
  if (!dispatchTarget.value) return
  loading.value = true
  errorMessage.value = ''
  try {
    const result = await reportDispatch(Number(dispatchTarget.value.id), dispatchNo.value.trim())
    notice.value = result.message
    dispatchTarget.value = null
    await Promise.all([loadPage(), searchClaims()])
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '派单补报失败'
  } finally {
    loading.value = false
  }
}

async function searchClaims() {
  errorMessage.value = ''
  try {
    const result = await listClaims({
      recovery_no: claimQuery.value.recovery_no.trim() || undefined,
      executor: claimQuery.value.executor.trim() || undefined,
    })
    claims.value = result.items
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '已领记录查询失败'
  }
}

onMounted(searchClaims)
</script>

<style scoped>
.panel {
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 14px 16px;
  margin-bottom: 14px;
}
.panel h3 {
  margin: 0 0 10px;
  font-size: 15px;
}
.hint {
  color: var(--muted);
  font-size: 12px;
  margin: 6px 0 0;
}
.ok-text {
  color: #067647;
}
.pager {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-top: 10px;
}
.create-field {
  display: block;
  margin-bottom: 12px;
}
.create-field span {
  display: block;
  font-size: 12px;
  color: var(--muted);
  margin-bottom: 4px;
}
.create-field input {
  width: 100%;
  padding: 6px 8px;
  border: 1px solid var(--border);
  border-radius: 6px;
}
</style>
