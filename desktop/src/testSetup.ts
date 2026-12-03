/**
 * jsdom 不实现伪元素的布局计算；Ant Design 会在浮层/动画初始化时调用
 * getComputedStyle(element, '::before')，原生实现会向 stderr 打警告。
 * 测试不依赖伪元素的真实布局，因此把伪元素参数归一为普通元素计算，
 * 保留普通 getComputedStyle 的行为，避免噪声掩盖真正的断言失败。
 */
if (typeof window !== 'undefined') {
  const nativeGetComputedStyle = window.getComputedStyle.bind(window);
  window.getComputedStyle = (element: Element) => nativeGetComputedStyle(element, null);
}
