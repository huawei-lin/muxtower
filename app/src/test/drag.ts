import { act } from '@testing-library/react'
import { vi } from 'vitest'

/** Ends a test that dragged with the mouse or a finger: waits out dnd-kit's click guard. Once a drag starts,
 *  its pointer sensor stops every click on the document (a capture listener: the drop's own click chooses
 *  nothing) and takes the guard off in a 50 ms timer after the drop (its `detach`). jsdom's document outlives
 *  the test, so without this the next test's clicks are stopped while that timer runs: a fast runner starts
 *  the next test within 50 ms, and its clicks are lost by speed and order alone. Set after the sensor's, this
 *  timer runs after it. Under fake timers it runs the pending ones instead: a fake timer still pending when the
 *  real ones come back is dropped, never run, and the guard would stay for the rest of the file. */
export async function letGoOfDrag(): Promise<void> {
  if (vi.isFakeTimers()) vi.runOnlyPendingTimers()
  else await act(() => new Promise<void>((resolve) => setTimeout(resolve, 50)))
}
