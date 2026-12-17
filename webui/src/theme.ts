import { reactive, watchEffect } from 'vue'
import { theme as antTheme } from 'ant-design-vue'

// 组件和自定义样式共用一份配色，按钮、链接及弹窗的色阶由 Ant Design Vue 推导。
export const theme = reactive({
  token: {
    colorPrimary: '#096c61',
    colorText: '#142d31',
    colorBorder: '#cddad8',
    colorTextPlaceholder: '#82918f',
    fontFamily: '"Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif',
    controlHeightLG: 46,
    fontSizeLG: 15,
    borderRadius: 8,
    borderRadiusLG: 10
  }
})

// 允许在运行时更新令牌，避免重写页面中其他组件的 style 标签。
watchEffect(() => {
  const palette = antTheme.defaultAlgorithm({ ...antTheme.defaultSeed, ...theme.token })
  const style = document.documentElement.style
  style.setProperty('--primary', palette.colorPrimary)
  style.setProperty('--primary-hover', palette.colorPrimaryHover)
})
