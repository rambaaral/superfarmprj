(function (global) {
  'use strict';
  // 작은 사건 알림기. 미션 완료(missionComplete)·과정 완료(courseComplete)·시험 제출(examSubmit) 신호를 밖으로 알린다.
  // 지금(0.4.0)은 브라우저 안에서만 쓰고 서버로 보내지 않는다. 서버 채점 설계는 impl/EXAM-SIGNAL.md.
  const TYPES = Object.freeze(['missionComplete', 'courseComplete', 'examSubmit']);
  class Events {
    constructor() { this.handlers = Object.fromEntries(TYPES.map(t => [t, new Set()])); }
    on(type, fn) {
      if (!this.handlers[type]) throw Error('unknown event ' + type);
      this.handlers[type].add(fn);
      return () => this.off(type, fn);
    }
    off(type, fn) { this.handlers[type]?.delete(fn); }
    emit(type, payload) {
      if (!this.handlers[type]) throw Error('unknown event ' + type);
      for (const fn of [...this.handlers[type]]) { try { fn(payload); } catch (e) { /* 받는 쪽 오류가 연습 화면을 멈추지 않게 한다 */ } }
    }
  }
  Events.TYPES = TYPES;
  const H = global.HPCTraining = global.HPCTraining || {};
  H.Events = Events;
  // 채점 연결 자리(adapter slot). 기본은 아무것도 하지 않는다. 나중에 WordPress REST 제출을 붙일 때 이 객체의 submit만 바꾼다.
  if (!H.grading) H.grading = { submit: () => Promise.resolve({ sent: false, reason: '0.4.0에는 서버 제출이 없습니다' }) };
  if (typeof module !== 'undefined') module.exports = { Events };
})(typeof window !== 'undefined' ? window : globalThis);
