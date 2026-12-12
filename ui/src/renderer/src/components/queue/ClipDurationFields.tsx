import { t } from '../../lib/i18n'

type Props = {
  minimum?: number
  maximum?: number
  long?: boolean
  onMinimum: (value: number | undefined) => void
  onMaximum: (value: number | undefined) => void
}

export default function ClipDurationFields({ minimum, maximum, long, onMinimum, onMaximum }: Props): JSX.Element {
  return (
    <div className="flex flex-wrap gap-3">
      <label className="text-sm">
        {t('Minimum clip length (s)')}{' '}
        <input className="input !w-20" type="number" min={10} max={180} step={1}
          value={minimum ?? ''} placeholder={long ? '61' : '–'}
          onChange={e => onMinimum(e.target.value === '' ? undefined : e.target.valueAsNumber)} />
      </label>
      <label className="text-sm">
        {t('Maximum clip length (s)')}{' '}
        <input className="input !w-20" type="number" min={10} max={180} step={1}
          value={maximum ?? ''} placeholder={long ? '180' : '–'}
          onChange={e => onMaximum(e.target.value === '' ? undefined : e.target.valueAsNumber)} />
      </label>
    </div>
  )
}
