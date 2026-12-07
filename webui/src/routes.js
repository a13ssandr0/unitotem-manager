const routes = [
  {
    path: '/',
    component: () => import('@/base.vue'),
    children: [
      {
        path: '',
        name: 'Home',
        component: () => import('@/pages/scheduler.vue'),
      },
      {
        path: '/settings',
        name: 'Settings',
        children: [
          {
            path: 'audio',
            name: 'Audio',
            component: () => import('@/pages/settings/audio.vue'),
          },
          {
            path: 'display',
            name: 'Display',
            component: () => import('@/pages/settings/display.vue'),
          },
          {
            path: 'remote',
            name: 'Remote control',
            component: () => import('@/pages/settings/remote.vue'),
          },
          {
            path: 'users',
            name: 'Users and permissions',
            component: () => import('@/pages/settings/users.vue'),
          },
          {
            path: 'timers',
            name: 'Timers',
            component: () => import('@/pages/settings/timers.vue'),
          },
          {
            path: 'datetime',
            name: 'Date and time',
            component: () => import('@/pages/settings/datetime.vue'),
          },
          {
            path: 'network',
            name: 'Network',
            component: () => import('@/pages/settings/network.vue'),
          },
          {
            path: 'updates',
            name: 'Updates',
            component: () => import('@/pages/settings/updates.vue'),
          },
          {
            path: 'telemetry',
            name: 'Usage data',
            component: () => import('@/pages/settings/telemetry.vue'),
          },
          {
            path: 'backup',
            name: 'Backup and restore',
            component: () => import('@/pages/settings/backup.vue'),
          },
          {
            path: 'benchmark',
            name: 'Benchmark',
            component: () => import('@/pages/settings/benchmark.vue'),
          },
        ]
      },
      {
        path: '/viewers',
        name: 'Viewers',
        component: () => import('@/pages/viewers.vue'),
      },
      {
        path: '/info',
        name: 'Info',
        component: () => import('@/pages/info.vue'),
      },
      // Catch-all route for 404 pages
      {
        path: '/:pathMatch(.*)*',
        name: 'NotFound',
        component: () => import('@/pages/NotFound.vue'),
      },
    ],
  },
  {
    path: '/login',
    name: 'Login',
    component: () => import('@/pages/login.vue'),
  },
  // First access: the server renders this page (routers/setup.py) and looks its chunk up in the build manifest, so it must be a
  // route here, or Vite does not build it and the page is blank
  {
    path: '/setup',
    name: 'Setup',
    component: () => import('@/pages/setup.vue'),
  },
]

export default routes
