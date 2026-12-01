import { createApp } from 'vue'
import { createRouter, createWebHistory } from 'vue-router'
import App from './App.vue'
import { initAuth } from './auth'
import VideoList from './views/VideoList.vue'
import VideoDetail from './views/VideoDetail.vue'
import SearchView from './views/SearchView.vue'
import './style.css'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', component: VideoList },
    { path: '/videos/:id', component: VideoDetail, props: true },
    { path: '/search', component: SearchView },
  ],
})

initAuth()
  .then(() => createApp(App).use(router).mount('#app'))
  .catch((err) => {
    document.getElementById('app')!.textContent = `Could not reach the login server: ${err}`
  })
