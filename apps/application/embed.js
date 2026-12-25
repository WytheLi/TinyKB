// 嵌入代码只信任当前脚本自身来源，聊天内容与宿主页隔离。
(() => {
  const source = new URL(document.currentScript.src)
  const token = source.searchParams.get('token')
  const allowed = /*origins*/null
  if (!token || (allowed && !allowed.includes(location.origin))) return

  /** 异步加载脚本时等待宿主页可用，再挂载悬浮按钮。 */
  function mount() {
    const frame = document.createElement('iframe')
    frame.title = 'TinyKB 对话'
    frame.referrerPolicy = 'no-referrer'
    // 允许访客在对话内主动请求录音，麦克风仍由浏览器单独征求授权。
    frame.allow = 'microphone'
    frame.style.cssText = 'position:fixed;z-index:2147483646;right:16px;bottom:80px;width:min(420px,94vw);height:min(640px,78vh);border:0;border-radius:14px;box-shadow:0 8px 40px #192b5733;background:white'
    frame.hidden = true
    const expand = document.createElement('button')
    expand.type = 'button'
    expand.hidden = true
    expand.textContent = '放大'
    expand.style.cssText = 'position:fixed;z-index:2147483647;right:128px;bottom:20px;border:1px solid #dbe7e4;border-radius:24px;padding:12px 20px;color:#235ce0;background:white;cursor:pointer'
    let large = false
    expand.onclick = () => {
      large = !large
      frame.style.width = large ? 'calc(100vw - 32px)' : 'min(420px,94vw)'
      frame.style.height = large ? 'calc(100dvh - 96px)' : 'min(640px,78vh)'
      expand.textContent = large ? '还原' : '放大'
    }
    const hint = document.createElement('button')
    hint.type = 'button'
    hint.textContent = '您好，有什么可以帮您？'
    hint.style.cssText = 'position:fixed;z-index:2147483646;right:20px;bottom:80px;padding:12px 20px;background:white;color:#234;border:1px solid #dbe7e4;border-radius:12px;cursor:pointer'
    const button = document.createElement('button')
    button.type = 'button'
    button.textContent = '在线咨询'
    button.style.cssText = 'position:fixed;z-index:2147483647;right:20px;bottom:20px;border:0;border-radius:24px;padding:12px 20px;color:white;background:#235ce0;cursor:pointer'
    button.onclick = () => {
      hint.remove()
      if (!frame.src) frame.src = source.origin + '/chat/' + encodeURIComponent(token) + '?mode=embed'
      frame.hidden = !frame.hidden
      expand.hidden = frame.hidden
      button.textContent = frame.hidden ? '在线咨询' : '关闭对话'
    }
    hint.onclick = () => button.click()
    document.body.append(frame, expand, button, hint)
    window.setTimeout(() => hint.remove(), 8000)
  }
  if (document.body) mount()
  else document.addEventListener('DOMContentLoaded', mount, { once: true })
})()
