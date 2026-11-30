import {
  PALETTE_AREA,
  ROUTES_AREA,
  SIDEBAR_NAV_AREA,
  STATUSBAR_AREAS,
  host,
  useQueryClient,
  type HermesPlugin
} from '@hermes/plugin-sdk'
import { useEffect } from 'react'

import { bindContext } from './api'
import { InspectorPage } from './components/InspectorPage'
import { StatusChip } from './components/StatusChip'
import { invalidateInspectorQueries } from './queries'

function EventBridge({ onSubscribe }: { onSubscribe: (invalidate: () => void) => () => void }) {
  const queryClient = useQueryClient()
  useEffect(() => {
    return onSubscribe(() => invalidateInspectorQueries(queryClient))
  }, [queryClient, onSubscribe])
  return null
}

function InspectorRoot({
  subscribe
}: {
  subscribe: (invalidate: () => void) => () => void
}) {
  return (
    <>
      <EventBridge onSubscribe={subscribe} />
      <InspectorPage />
    </>
  )
}

const plugin: HermesPlugin = {
  id: 'llm-interceptor',
  name: 'LLM Interceptor',
  description: 'Inspect recorded Hermes LLM API requests, prompts, responses, and token usage.',
  defaultEnabled: false,
  register(ctx) {
    ctx.onDispose(bindContext(ctx))

    const listeners = new Set<() => void>()
    const notifyListeners = () => {
      for (const fn of listeners) fn()
    }

    ctx.onEvent('plugin.llm-interceptor.request.recorded', notifyListeners)
    ctx.onEvent('plugin.llm-interceptor.data.pruned', notifyListeners)

    const subscribe = (fn: () => void) => {
      listeners.add(fn)
      return () => {
        listeners.delete(fn)
      }
    }

    ctx.registerMany([
      {
        id: 'page',
        area: ROUTES_AREA,
        data: { path: '/llm-interceptor' },
        render: () => <InspectorRoot subscribe={subscribe} />
      },
      {
        id: 'nav',
        area: SIDEBAR_NAV_AREA,
        order: 60,
        data: {
          path: '/llm-interceptor',
          label: 'LLM Interceptor',
          codicon: 'pulse'
        }
      },
      {
        id: 'chip',
        area: STATUSBAR_AREAS.right,
        order: 70,
        render: () => <StatusChip subscribe={subscribe} />
      },
      {
        id: 'open',
        area: PALETTE_AREA,
        data: {
          id: 'llm-interceptor.open',
          label: 'Open LLM Interceptor',
          keywords: ['llm', 'interceptor', 'inspector', 'requests', 'prompts', 'tokens'],
          run: () => host.navigate('/llm-interceptor')
        }
      }
    ])
  }
}

export default plugin
