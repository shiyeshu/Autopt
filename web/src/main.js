import { createApp } from 'vue'
import * as ElementPlusIconsVue from '@element-plus/icons-vue'
import 'element-plus/theme-chalk/dark/css-vars.css'

import App from './App.vue'
import router from './router'
import { appStore } from './stores/app'
import './styles/main.css'

const app = createApp(App)

// 图标全局注册（模板中大量使用字符串图标名；组件库本身已按需引入）
for (const [key, component] of Object.entries(ElementPlusIconsVue)) {
  app.component(key, component)
}

app.use(router)

// 初始化主题（默认暗色调，仅当用户显式保存过 light 时才用亮色）
const saved = localStorage.getItem('autopt-theme')
appStore.theme = saved === 'light' ? 'light' : 'dark'
appStore.applyTheme()

app.mount('#app')
