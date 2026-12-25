export interface ScreenObservation {
  timestamp: string;
  activeWindowTitle: string;
  width: number;
  height: number;
  elements: { role: string; name: string; x: number; y: number; width: number; height: number }[];
}

export interface ComputerAction {
  kind: "click" | "type" | "scroll" | "key";
  x?: number;
  y?: number;
  text?: string;
  requiresApproval?: boolean;
}

export interface ComputerDriver {
  observe(): Promise<ScreenObservation>;
  perform(action: ComputerAction): Promise<{ executed: boolean; detail?: string }>;
}

/**
 * Enforces Antigravity/Fox Section 14 Computer-Use Cycle:
 * Observe -> Validate Coordinates/Bounds -> Execute -> Re-Observe + Human Takeover Gate.
 */
export class ComputerUseController {
  private pausedForTakeover = false;

  constructor(private readonly driver: ComputerDriver) {}

  public pauseForTakeover(): void {
    this.pausedForTakeover = true;
  }

  public resume(): void {
    this.pausedForTakeover = false;
  }

  public async executeVerifiedAction(
    action: ComputerAction,
    requestApproval?: (action: ComputerAction) => Promise<boolean>,
  ): Promise<{ succeeded: boolean; before: ScreenObservation; after?: ScreenObservation; error?: string }> {
    if (this.pausedForTakeover) {
      throw new Error("Computer-use paused for human takeover.");
    }
    const before = await this.driver.observe();
    if (action.x !== undefined && (action.x < 0 || action.x > before.width)) {
      return { succeeded: false, before, error: `Target X coordinate ${action.x} outside viewport ${before.width}` };
    }
    if (action.y !== undefined && (action.y < 0 || action.y > before.height)) {
      return { succeeded: false, before, error: `Target Y coordinate ${action.y} outside viewport ${before.height}` };
    }
    if (action.requiresApproval && requestApproval) {
      const approved = await requestApproval(action);
      if (!approved) return { succeeded: false, before, error: "Action rejected by user" };
    }

    const res = await this.driver.perform(action);
    const after = await this.driver.observe();
    return { succeeded: res.executed, before, after, error: res.executed ? undefined : res.detail };
  }
}
