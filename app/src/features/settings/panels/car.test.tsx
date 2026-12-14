import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it } from 'vitest'
import { useLiveAudio } from '@/features/voice/live/audio-prefs'
import { useAudioStatus } from '@/features/voice/live/status'
import { useCallRoute } from '@/features/voice/live/call-audio'
import { deviceRow } from '../model/device-rows'
import { Car } from './car'

const Mic = deviceRow('device.live_mic')!.Row

afterEach(() => {
  useLiveAudio.setState({ mic: 'default', processing: true, nextTrack: 'read', callAudio: 'auto' })
  useCallRoute.setState({ open: false })
  useAudioStatus.setState({ input: null, processing: null, note: null, handlers: false, loop: 'off' })
})

it('sets the microphone, voice processing and the car’s ⏭, and says what is in use, as it changes', () => {
  render(
    <>
      <Mic />
      <Car />
    </>,
  )
  fireEvent.change(screen.getByRole('combobox', { name: 'Microphone' }), { target: { value: 'bluetooth' } })
  fireEvent.click(screen.getByRole('switch', { name: 'Voice processing' }))
  fireEvent.click(screen.getByRole('radio', { name: 'Send' }))
  expect(useLiveAudio.getState()).toMatchObject({ mic: 'bluetooth', processing: false, nextTrack: 'send' })

  const now = screen.getByRole('status', { name: 'Live audio now' })
  expect(now.textContent).toBe('Now: Live is off · media controls not held')
  act(() =>
    useAudioStatus.setState({
      input: 'Speakerphone',
      processing: false,
      note: 'Bluetooth microphone not found: using the default',
      handlers: true,
      loop: 'playing',
    }),
  )
  expect(now.textContent).toBe(
    'Now: Speakerphone (Bluetooth microphone not found: using the default) · voice processing off · read-aloud as media · media controls held',
  )
})

it('read-aloud through the call audio is auto by default, on or off by choice; the line says which', () => {
  render(<Car />)
  expect(screen.getByRole('radio', { name: 'Auto' })).toBeChecked()
  expect(screen.getByText(/Auto: on for a phone or tablet/)).toBeInTheDocument()
  fireEvent.click(screen.getByRole('radio', { name: 'Off' }))
  expect(useLiveAudio.getState().callAudio).toBe('off')
  fireEvent.click(screen.getByRole('radio', { name: 'On' }))
  expect(useLiveAudio.getState().callAudio).toBe('on')
  act(() => {
    useAudioStatus.setState({ input: 'Bluetooth headset', processing: true, note: null, handlers: false, loop: 'off' })
    useCallRoute.setState({ open: true })
  })
  expect(screen.getByRole('status', { name: 'Live audio now' }).textContent).toBe(
    'Now: Bluetooth headset · voice processing on · read-aloud through the call audio · media controls not held',
  )
})

it('takes a kept yes/no from before: off stays off, on (the old default) becomes auto', async () => {
  for (const [kept, now] of [
    [false, 'off'],
    [true, 'auto'],
  ] as const) {
    localStorage.setItem('muxtower.live.audio', JSON.stringify({ state: { mic: 'phone', callAudio: kept }, version: 1 }))
    await useLiveAudio.persist.rehydrate()
    expect(useLiveAudio.getState()).toMatchObject({ mic: 'phone', callAudio: now })
  }
  localStorage.removeItem('muxtower.live.audio')
})
