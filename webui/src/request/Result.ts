/** TinyKB 标准响应，保留通用工具中构造成功与失败结果的入口。 */
export class Result<T> {
  /** data 可包含 0、false 等合法的业务值。 */
  constructor(public message: string, public code: number, public data: T) {}

  /** 构造本地成功结果。 */
  static success<T>(data: T) {
    return new Result('请求成功', 200, data)
  }

  /** 错误结果不携带业务数据。 */
  static error(message: string, code: number) {
    return new Result(message, code, null)
  }
}

/** 列表分页信息，页码、每页条数和总记录数分别计数。 */
export interface Page<T> {
  records: T[]
  current: number
  size: number
  total: number
  hasNext: boolean
}

export default Result
