import { useState } from 'react'
import { isAxiosError } from 'axios'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { integrationService, type CommunicationRoutes, type IntegrationConnection, type SupportedProvider } from '@/services/integrationService'
import { routeOptions, routeValue } from './integrationRouting'
import StatusBadge from '@/components/shared/StatusBadge'
import PageHeader from '@/components/shared/PageHeader'

const CAPABILITIES = [['communication', 'Communication'], ['payment', 'Payments'], ['document_storage', 'Document Storage']] as const
const COMMUNICATION_CHANNELS: { key: keyof CommunicationRoutes; label: string }[] = [
  { key: 'SMS', label: 'SMS provider' },
  { key: 'WHATSAPP', label: 'WhatsApp provider' },
]
type Field = { field_code: string; label: string; required: boolean; help?: string }

const inputCls = 'mt-1 block w-full rounded-lg border border-gray-300 px-3 py-2 text-sm font-normal focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary/30 disabled:bg-gray-50 disabled:text-gray-500'
const labelCls = 'block text-sm font-medium text-gray-700'
const Help = ({ text }: { text?: string }) => text ? <span className="mt-1 block text-xs font-normal text-gray-500">{text}</span> : null
const smallBtn = 'rounded border border-gray-300 px-2.5 py-1 text-xs font-medium text-gray-700 hover:bg-gray-50 disabled:opacity-50'

function Card({ title, description, children }: { title: string; description?: string; children: ReactNode }) {
  return <section className="overflow-hidden rounded-lg border border-gray-200 bg-white">
    <div className="border-b border-gray-200 px-5 py-4">
      <h2 className="font-semibold text-gray-900">{title}</h2>
      {description && <p className="mt-1 text-sm text-gray-500">{description}</p>}
    </div>
    {children}
  </section>
}

function FieldGroup({ title, hint, children }: { title: string; hint?: string; children: ReactNode }) {
  return <fieldset className="space-y-3 border-t border-gray-200 pt-4">
    <legend className="sr-only">{title}</legend>
    <div>
      <p className="text-xs font-semibold uppercase tracking-wide text-gray-500">{title}</p>
      {hint && <p className="mt-0.5 text-xs text-gray-500">{hint}</p>}
    </div>
    {children}
  </fieldset>
}

function errorMessage(error: unknown, fallback: string) {
  return isAxiosError(error) ? error.response?.data?.detail ?? error.message : fallback
}

export default function IntegrationsAdminPage() {
  const queryClient = useQueryClient()
  const [capability, setCapability] = useState('communication')
  const [providerCode, setProviderCode] = useState('')
  const [environment, setEnvironment] = useState('TEST')
  const [connectionName, setConnectionName] = useState('')
  const [values, setValues] = useState<Record<string, string>>({})
  const [detailsId, setDetailsId] = useState<string | null>(null)
  const [editing, setEditing] = useState<IntegrationConnection | null>(null)
  const [editName, setEditName] = useState('')
  const [editEnvironment, setEditEnvironment] = useState('TEST')
  const [editPublicValues, setEditPublicValues] = useState<Record<string, string>>({})
  const [editSecrets, setEditSecrets] = useState<Record<string, string>>({})
  const providers = useQuery({ queryKey: ['supported-integrations'], queryFn: integrationService.providers })
  const connections = useQuery({ queryKey: ['integration-connections'], queryFn: integrationService.connections })
  const routes = useQuery({ queryKey: ['communication-routes'], queryFn: integrationService.communicationRoutes })
  const eligible = (providers.data ?? []).filter(provider => provider.capability === capability)
  const selected: SupportedProvider | undefined = eligible.find(provider => provider.provider_code === providerCode)
  const editingProvider = providers.data?.find(provider => provider.provider_code === editing?.provider)
  const refreshConnections = () => queryClient.invalidateQueries({ queryKey: ['integration-connections'] })
  const routeMutation = useMutation({
    mutationFn: ({ channel, value }: { channel: keyof CommunicationRoutes; value: string }) => {
      if (!value) return integrationService.clearCommunicationRoute(channel)
      const [provider, environment] = value.split('|')
      if (!provider || !environment) throw new Error('Invalid communication route selection')
      return integrationService.setCommunicationRoute(channel, { provider, environment })
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['communication-routes'] }),
  })
  const create = useMutation({
    mutationFn: () => integrationService.create({
      provider_code: providerCode, capability, environment, connection_name: connectionName || undefined,
      public_configuration: Object.fromEntries((selected?.public_fields ?? []).map(field => [field.field_code, values[field.field_code] ?? ''])),
      secrets: Object.fromEntries((selected?.secret_fields ?? []).map(field => [field.field_code, values[field.field_code] ?? ''])),
    }),
    onSuccess: () => { refreshConnections(); setProviderCode(''); setConnectionName(''); setValues({}) },
  })
  const edit = useMutation({
    mutationFn: async () => {
      if (!editing) throw new Error('No integration selected')
      await integrationService.update(editing.provider, { environment: editEnvironment, connection_name: editName, public_configuration: editPublicValues })
      for (const [credentialType, secret] of Object.entries(editSecrets)) {
        if (secret.trim()) await integrationService.rotateSecret(editing.provider, { environment: editEnvironment, credential_type: credentialType, secret })
      }
    },
    onSuccess: () => { refreshConnections(); setEditing(null); setEditSecrets({}) },
  })
  const toggle = useMutation({
    mutationFn: ({ connection, action }: { connection: IntegrationConnection; action: 'enable' | 'disable' }) => action === 'enable' ? integrationService.enable(connection.provider, connection.environment) : integrationService.disable(connection.provider, connection.environment),
    onSuccess: refreshConnections,
  })
  // HMS-R044: only the payment accounts can be tested so far; a live one must pass before it can be enabled.
  const check = useMutation({
    mutationFn: (connection: IntegrationConnection) => integrationService.test(connection.provider, { environment: connection.environment, credential_type: connection.capability }),
    onSettled: refreshConnections,
  })
  const canEnable = (connection: IntegrationConnection) => connection.status === 'DISABLED' || (connection.environment === 'LIVE' && connection.status === 'TEST')
  const fieldInput = (field: Field, secret = false) => <label key={field.field_code} className={labelCls}>
    {field.label}{field.required ? ' *' : ''}
    <input aria-label={field.label} type={secret ? 'password' : 'text'} autoComplete={secret ? 'new-password' : 'off'} value={values[field.field_code] ?? ''} onChange={event => setValues(current => ({ ...current, [field.field_code]: event.target.value }))} className={inputCls} />
    <Help text={field.help} />
  </label>
  const beginEdit = (connection: IntegrationConnection) => { setEditing(connection); setEditName(connection.connection_name ?? ''); setEditEnvironment(connection.environment); setEditPublicValues(connection.public_configuration); setEditSecrets({}) }
  const selectCapability = (next: string) => { setCapability(next); setProviderCode(''); setValues({}) }
  const communicationProviders = (providers.data ?? []).filter(provider => provider.capability === 'communication')
  const providerName = (code: string) => providers.data?.find(provider => provider.provider_code === code)?.display_name ?? code

  return <div className="mx-auto max-w-6xl space-y-5 p-6">
    <PageHeader title="Integrations" note="Add and configure supported provider connections for this hospital." />

    <Card title="Communication channel routing" description="Choose which provider sends this hospital's SMS and WhatsApp messages. Credentials remain write-only.">
      <div className="space-y-4 p-5">
        <div className="grid gap-4 sm:grid-cols-2">
          {COMMUNICATION_CHANNELS.map(({ key, label }) => {
            const selectedRoute = routes.data?.[key]
            const options = routeOptions(key, providers.data ?? [], connections.data ?? [], selectedRoute)
            const currentValue = selectedRoute ? routeValue(selectedRoute.provider, selectedRoute.environment) : ''
            return <label key={key} className={labelCls}>{label}
              <select
                aria-label={label}
                value={currentValue}
                disabled={routes.isLoading || connections.isLoading || providers.isLoading || routeMutation.isPending}
                onChange={event => routeMutation.mutate({ channel: key, value: event.target.value })}
                className={inputCls}
              >
                <option value="">Not selected</option>
                {options.map(option => <option key={option.value} value={option.value} disabled={option.disabled}>{option.label}</option>)}
              </select>
            </label>
          })}
        </div>
        {communicationProviders.length > 0 && <p className="text-xs text-gray-500">
          Supported providers: {communicationProviders.map(provider => `${provider.display_name} (${provider.supported_channels.map(channel => channel === 'WHATSAPP' ? 'WhatsApp' : channel).join(', ')})`).join(' · ')}.
          {' '}To use one, add it under Add Integration, then enable it; it can then be chosen here. Other providers will appear here once they are integrated.
        </p>}
        {routeMutation.isError && <p role="alert" className="text-sm text-red-600">{errorMessage(routeMutation.error, 'Could not save this communication route.')}</p>}
        {routes.isError && <p role="alert" className="text-sm text-red-600">Could not load communication routes.</p>}
      </div>
    </Card>

    <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_400px]">
      <Card title="Configured Connections">
        {connections.isLoading ? <p className="p-5 text-sm text-gray-500">Loading connections...</p> : connections.data?.length ? <div className="divide-y divide-gray-100">{connections.data.map(connection => <div key={connection.id} className="px-5 py-4 text-sm">
          <div className="flex items-start justify-between gap-3">
            <div><p className="font-medium text-gray-900">{connection.connection_name || providerName(connection.provider)}</p><p className="text-gray-500">{providerName(connection.provider)} · {connection.capability} · {connection.environment}</p></div>
            <StatusBadge kind="integration" status={connection.status} />
          </div>
          {detailsId === connection.id && <div className="mt-3 rounded-md bg-gray-50 p-3 text-xs text-gray-600"><p className="font-medium text-gray-700">Public configuration</p>{Object.entries(connection.public_configuration).map(([key, value]) => <p key={key} className="mt-1"><span className="font-medium">{key}:</span> {value}</p>)}<p className="mt-2"><span className="font-medium">Secrets:</span> configured and write-only</p><p className="mt-1"><span className="font-medium">Credential version:</span> {connection.credential_version ?? 1}</p>{connection.capability === 'payment' && connection.endpoint_id && <p className="mt-1 break-all"><span className="font-medium">Webhook address (enter it in this Razorpay account, for payment.captured and refund.failed):</span> {`${window.location.origin}/api/v1/integrations/webhooks/razorpay/${connection.endpoint_id}`}</p>}{connection.provider === 'msg91' && connection.endpoint_id && <p className="mt-1 break-all"><span className="font-medium">Webhook address (enter it in MSG91 for delivery reports and replies, with the header X-HMS-Webhook-Secret holding the webhook secret saved here):</span> {`${window.location.origin}/api/v1/integrations/webhooks/msg91/${connection.endpoint_id}`}</p>}</div>}
          <div className="mt-3 flex flex-wrap gap-2">
            <button type="button" onClick={() => setDetailsId(detailsId === connection.id ? null : connection.id)} className={smallBtn}>{detailsId === connection.id ? 'Hide details' : 'View details'}</button>
            <button type="button" onClick={() => beginEdit(connection)} className={smallBtn}>Amend</button>
            <button type="button" onClick={() => toggle.mutate({ connection, action: canEnable(connection) ? 'enable' : 'disable' })} disabled={toggle.isPending} className={smallBtn}>{canEnable(connection) ? 'Enable' : 'Disable'}</button>
            {connection.capability === 'payment' && <button type="button" onClick={() => check.mutate(connection)} disabled={check.isPending} className={smallBtn}>{check.isPending && check.variables?.id === connection.id ? 'Testing...' : 'Test'}</button>}
          </div>
          {check.variables?.id === connection.id && check.data && (check.data.success
            ? <p role="status" className="mt-2 text-sm text-green-800">Razorpay accepts these keys.{connection.status !== 'LIVE' && ' You can enable this account now.'}</p>
            : <p role="alert" className="mt-2 text-sm text-red-700">{check.data.error}</p>)}
          {check.variables?.id === connection.id && check.isError && <p role="alert" className="mt-2 text-sm text-red-700">{errorMessage(check.error, 'The test could not be made.')}</p>}
        </div>)}</div> : <p className="p-5 text-sm text-gray-500">No provider connections configured yet. Add one using the form on the right.</p>}
        {toggle.isError && <p role="alert" className="border-t border-red-100 px-5 py-3 text-sm text-red-600">{errorMessage(toggle.error, 'Could not change the integration status.')}</p>}
      </Card>

      <Card title={editing ? `Amend ${providerName(editing.provider)}` : 'Add Integration'} description={editing ? undefined : 'New connections are saved disabled. Enable them from Configured Connections when ready.'}>
        {editing ? <form onSubmit={event => { event.preventDefault(); edit.mutate() }} className="space-y-4 p-5">
          <label className={labelCls}>Connection Name<input aria-label="Edit Connection Name" value={editName} onChange={event => setEditName(event.target.value)} className={inputCls} /></label>
          <label className={labelCls}>Environment<select aria-label="Edit Environment" value={editEnvironment} disabled className={inputCls}><option>TEST</option><option>LIVE</option></select></label>
          {/* Only the provider's current fields are shown; values of retired fields are sent back unchanged and kept. */}
          {(editingProvider?.public_fields.length ?? 0) > 0 && <FieldGroup title="Settings">
            {editingProvider!.public_fields.map(field => <label key={field.field_code} className={labelCls}>{field.label}<input aria-label={`Edit ${field.field_code}`} value={editPublicValues[field.field_code] ?? ''} onChange={event => setEditPublicValues(current => ({ ...current, [field.field_code]: event.target.value }))} className={inputCls} /><Help text={field.help} /></label>)}
          </FieldGroup>}
          <FieldGroup title="Rotate secrets" hint="Existing secrets are hidden. Leave blank to keep them unchanged.">
            {(editingProvider?.secret_fields ?? []).map(field => <label key={field.field_code} className={labelCls}>{field.label}<input aria-label={`Rotate ${field.field_code}`} type="password" autoComplete="new-password" value={editSecrets[field.field_code] ?? ''} onChange={event => setEditSecrets(current => ({ ...current, [field.field_code]: event.target.value }))} className={inputCls} /><Help text={field.help} /></label>)}
          </FieldGroup>
          <div className="flex gap-2 pt-1"><button type="submit" disabled={edit.isPending} className="flex-1 rounded-lg bg-primary py-2.5 text-sm font-medium text-white disabled:opacity-50">{edit.isPending ? 'Saving...' : 'Save changes'}</button><button type="button" onClick={() => setEditing(null)} className="rounded-lg border border-gray-300 px-4 text-sm font-medium text-gray-700 hover:bg-gray-50">Cancel</button></div>
          {edit.isError && <p role="alert" className="text-sm text-red-600">{errorMessage(edit.error, 'Could not amend this connection.')}</p>}
        </form> : <form onSubmit={event => { event.preventDefault(); create.mutate() }} className="space-y-4 p-5">
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-1">
            <label className={labelCls}>Capability<select aria-label="Capability" value={capability} onChange={event => selectCapability(event.target.value)} className={inputCls}>{CAPABILITIES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
            <label className={labelCls}>Provider<select aria-label="Provider" value={providerCode} onChange={event => { setProviderCode(event.target.value); setValues({}) }} className={inputCls}><option value="">Select provider</option>{eligible.map(provider => <option key={provider.provider_code} value={provider.provider_code}>{provider.display_name}</option>)}</select></label>
          </div>
          {selected && <>
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-1">
              <label className={labelCls}>Connection Name<input aria-label="Connection Name" value={connectionName} onChange={event => setConnectionName(event.target.value)} placeholder={`${selected.display_name} ${environment.toLowerCase()}`} className={inputCls} /></label>
              <label className={labelCls}>Environment<select aria-label="Environment" value={environment} onChange={event => setEnvironment(event.target.value)} className={inputCls}>{selected.supported_environments.map(item => <option key={item}>{item}</option>)}</select></label>
            </div>
            {selected.public_fields.length > 0 && <FieldGroup title="Settings">{selected.public_fields.map(field => fieldInput(field))}</FieldGroup>}
            {selected.secret_fields.length > 0 && <FieldGroup title="Credentials" hint="Stored encrypted and never shown again.">{selected.secret_fields.map(field => fieldInput(field, true))}</FieldGroup>}
            <button type="submit" disabled={create.isPending} className="w-full rounded-lg bg-primary py-2.5 text-sm font-medium text-white disabled:opacity-50">{create.isPending ? 'Saving...' : 'Save Disabled Connection'}</button>
            {create.isError && <p role="alert" className="text-sm text-red-600">{errorMessage(create.error, 'Could not save this connection.')}</p>}
          </>}
          {!selected && <p className="text-sm text-gray-500">Choose a provider to see the details it needs.</p>}
        </form>}
      </Card>
    </div>
  </div>
}
