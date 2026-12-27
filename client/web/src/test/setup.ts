import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";
afterEach(cleanup);
class RO { observe() {} unobserve() {} disconnect() {} }
Object.assign(globalThis, { ResizeObserver: RO, DOMMatrixReadOnly: class { m22 = 1; } });
HTMLDialogElement.prototype.showModal = function () { this.open = true; };
