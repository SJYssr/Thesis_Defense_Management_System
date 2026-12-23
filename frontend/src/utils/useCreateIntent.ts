import { useRoute, useRouter } from 'vue-router'

/** 工作台的“新建”只打开一次空表单，列表选项就绪后再调用。 */
export function useCreateIntent() {
  const route = useRoute()
  const router = useRouter()
  const entry = route.fullPath
  return (open: () => void) => {
    if (route.fullPath !== entry || route.query.create !== '1') return
    const query = { ...route.query }
    delete query.create
    void router.replace({ path: route.path, query, hash: route.hash })
    open()
  }
}
