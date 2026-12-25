import { useUserStore } from '@/stores/user'

/** 只翻译界面常量，用户输入的目录名、文档和模型名称保持原样。 */
const labels: Record<string, [string, string]> = {
  '首页': ['首頁', 'Home'],
  '应用': ['應用', 'Applications'],
  '数据集': ['知識庫', 'Knowledge'],
  '工具库': ['工具庫', 'Tools'],
  '数据设置': ['設定', 'Settings'],
  '修改密码': ['修改密碼', 'Change password'],
  '关于 TinyKB': ['關於 TinyKB', 'About TinyKB'],
  '退出': ['登出', 'Sign out'],
  '关闭': ['關閉', 'Close'],
  '当前版本': ['目前版本', 'Version'],
  '欢迎使用 TinyKB': ['歡迎使用 TinyKB', 'Welcome to TinyKB'],
  '查看应用': ['查看應用', 'Browse applications'],
  '管理知识库': ['管理知識庫', 'Manage knowledge'],
  '导入知识': ['匯入知識', 'Import knowledge'],
  '上传文档或同步网页，检查分段和问题。': ['上傳文件或同步網頁，檢查分段和問題。', 'Upload documents or sync web pages, then review the passages and questions.'],
  '创建助手': ['建立助手', 'Create an assistant'],
  '关联知识库，在发布前调试对话。': ['關聯知識庫，在發佈前測試對話。', 'Connect a knowledge base and test a conversation before publishing.'],
  '管理团队': ['管理團隊', 'Manage your team'],
  '添加成员，设置可访问的资源。': ['新增成員，設定可存取的資源。', 'Invite members and choose which resources they can access.'],
  '概览': ['概覽', 'Overview'],
  '编排': ['編排', 'Workflow'],
  '对话日志': ['對話記錄', 'Chat logs'],
  '设置': ['設定', 'Settings'],
  '命中测试': ['命中測試', 'Retrieval test'],
  '文档': ['文件', 'Documents'],
  '问题': ['問題', 'Questions'],
  '团队管理': ['團隊管理', 'Team'],
  '模型管理': ['模型管理', 'Models'],
  '用户管理': ['使用者管理', 'Users'],
  '邮箱设置': ['郵件設定', 'Email'],
  '应用列表': ['應用清單', 'Applications'],
  '知识库列表': ['知識庫清單', 'Knowledge bases'],
  '创建应用': ['建立應用', 'Create application'],
  '导入应用': ['匯入應用', 'Import application'],
  '创建数据集': ['建立知識庫', 'Create knowledge base'],
  '按名称搜索': ['依名稱搜尋', 'Search by name'],
  '搜索数据集名称': ['搜尋知識庫名稱', 'Search knowledge bases'],
  '搜索函数名称': ['搜尋函式名稱', 'Search functions'],
  '新建函数': ['新增函式', 'New function'],
  '内置工具': ['內建工具', 'Built-in tools'],
  '导入工具': ['匯入工具', 'Import tool'],
  '根目录': ['根目錄', 'Root'],
  '全部目录': ['全部目錄', 'All folders'],
  '新建目录': ['新增目錄', 'New folder'],
  '编辑目录': ['編輯目錄', 'Edit folder'],
  '移动资源': ['移動資源', 'Move resources'],
  '删除目录': ['刪除目錄', 'Delete folder'],
  '目录名称': ['目錄名稱', 'Folder name'],
  '上级目录': ['上層目錄', 'Parent folder'],
  '选择本人资源': ['選擇自己的資源', 'Choose your resources'],
  '移至': ['移至', 'Move to'],
  '描述': ['說明', 'Description'],
  '确认删除该空目录？': ['確定刪除此空目錄？', 'Delete this empty folder?'],
  '目录已更新': ['目錄已更新', 'Folder updated'],
  '请选择要移动的资源': ['請選擇要移動的資源', 'Choose the resources to move'],
  '请填写目录名称': ['請輸入目錄名稱', 'Enter the folder name']
}

/** 在渲染时读取当前账户的偏好，切换语言或切换账号时立即刷新。 */
export function useWorkspaceLabels() {
  const session = useUserStore()
  return (text: string) => {
    const language = session.user?.language
    if (language === 'zh-Hant') return labels[text]?.[0] ?? text
    if (language === 'en-US') return labels[text]?.[1] ?? text
    return text
  }
}
