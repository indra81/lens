import { createApp } from 'vue'
import { createRouter, createWebHistory } from 'vue-router'
import App from './App.vue'
import { initAuth } from './auth'
import { vuetify } from './vuetify'
import { APP_NAME } from './config'
import VideoList from './views/VideoList.vue'
import VideoDetail from './views/VideoDetail.vue'
import SearchView from './views/SearchView.vue'
import SeriesList from './views/SeriesList.vue'
import SeriesDetail from './views/SeriesDetail.vue'
import StatusView from './views/StatusView.vue'
import ConnectionsView from './views/ConnectionsView.vue'
import MusicView from './views/MusicView.vue'
import TagsView from './views/TagsView.vue'
import TimelineView from './views/TimelineView.vue'
import './style.css'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', component: VideoList },
    { path: '/videos/:id', component: VideoDetail, props: true },
    { path: '/series', component: SeriesList },
    { path: '/series/:id', component: SeriesDetail, props: true },
    { path: '/search', component: SearchView },
    // ownQuery: the page updates its own ?q= / ?tag= while in use, so it is kept, not reloaded.
    { path: '/connections', component: ConnectionsView, meta: { ownQuery: true } },
    { path: '/music', component: MusicView, meta: { ownQuery: true } },
    { path: '/topics', component: TagsView, meta: { ownQuery: true } },
    { path: '/tags', redirect: '/topics' },  // old address
    { path: '/timeline', component: TimelineView, meta: { ownQuery: true } },
    { path: '/status', component: StatusView },
  ],
  scrollBehavior: () => ({ top: 0 }),
})

document.title = APP_NAME

initAuth()
  .then(() => createApp(App).use(router).use(vuetify).mount('#app'))
  .catch((err) => {
    document.getElementById('app')!.textContent = `Could not reach the login server: ${err}`
  })
