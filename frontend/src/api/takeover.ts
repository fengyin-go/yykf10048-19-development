/** 超时回收接管流程接口：待接续查询单、分页领取、派单补报与已领记录追踪。 */
import { request } from './client'

export type TakeoverTicket = {
  id: number
  查询单号: string
  筛选条件: Record<string, string>
  快照ids: number[]
  快照条数: number
}

export type TakeoverClaim = {
  id: number
  受理编号: string
  查询单号: string
  回收记录id: number
  关联回收号: string
  执行器编号: string
  接管状态: string
  派单号: string
  备注: string
}

export type TicketPageItem = {
  id: number
  status: string
  租约编号: string
  回收时间: string
  超时时长?: string
  回收原因?: string
  接管状态?: string
  接管受理编号?: string
  接管执行器?: string
  派单号?: string
  已领取: boolean
  接管受理: TakeoverClaim | null
  [field: string]: string | number | boolean | TakeoverClaim | null | undefined
}

export type TicketPageResult = {
  ticket: TakeoverTicket
  items: TicketPageItem[]
  cursor: number
  size: number
  next_cursor: number | null
}

export type ClaimResult = {
  ok: boolean
  message: string
  created: boolean
  claim: TakeoverClaim
}

async function readJson<T>(response: Response): Promise<T> {
  const payload = await response.json()
  if (!response.ok) {
    throw new Error(payload?.detail ?? `接口返回 ${response.status}`)
  }
  return payload as T
}

export async function createTicket(filters: Record<string, string>): Promise<{ ticket: TakeoverTicket }> {
  const response = await request('/api/timeout-takeover/tickets', {
    method: 'POST',
    body: JSON.stringify({ filters }),
  })
  return readJson(response)
}

export async function fetchTicketPage(
  ticketId: number,
  cursor: number,
  size: number,
): Promise<TicketPageResult> {
  const response = await request(
    `/api/timeout-takeover/tickets/${ticketId}?cursor=${cursor}&size=${size}`,
  )
  return readJson(response)
}

export async function claimRecord(
  ticketId: number,
  timeoutId: number,
  executor: string,
  remark = '',
): Promise<ClaimResult> {
  const response = await request(
    `/api/timeout-takeover/tickets/${ticketId}/claims?timeout_id=${timeoutId}`,
    { method: 'POST', body: JSON.stringify({ executor, remark }) },
  )
  return readJson(response)
}

export async function reportDispatch(
  timeoutId: number,
  dispatchNo: string,
): Promise<{ ok: boolean; message: string; claim: TakeoverClaim }> {
  const response = await request(
    `/api/timeout-takeover/timeouts/${timeoutId}/dispatch`,
    { method: 'POST', body: JSON.stringify({ dispatch_no: dispatchNo }) },
  )
  return readJson(response)
}

export async function listClaims(params: {
  recovery_no?: string
  executor?: string
}): Promise<{ items: TakeoverClaim[]; total: number }> {
  const query = new URLSearchParams()
  if (params.recovery_no) query.set('recovery_no', params.recovery_no)
  if (params.executor) query.set('executor', params.executor)
  const response = await request(`/api/timeout-takeover/claims?${query.toString()}`)
  return readJson(response)
}
