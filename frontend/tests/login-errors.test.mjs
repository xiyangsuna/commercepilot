import assert from 'node:assert/strict';
import test from 'node:test';
import {
  AuthRequestError,
  BACKEND_UNREACHABLE_MESSAGE,
  loginErrorMessageForStatus,
} from '../src/loginErrors.ts';

test('401 password failure is never reported as backend disconnected', () => {
  assert.equal(loginErrorMessageForStatus(401, '用户名或密码错误'), '用户名或密码错误');
  assert.equal(loginErrorMessageForStatus(401, BACKEND_UNREACHABLE_MESSAGE), '用户名或密码错误');
  assert.equal(loginErrorMessageForStatus(401), '用户名或密码错误');
});

test('only missing login endpoint maps to backend disconnected', () => {
  assert.equal(loginErrorMessageForStatus(404), BACKEND_UNREACHABLE_MESSAGE);
  assert.equal(loginErrorMessageForStatus(500), '服务暂时不可用，请稍后重试');
});

test('auth error carries HTTP status for connection badge correction', () => {
  const err = new AuthRequestError('用户名或密码错误', 401);
  assert.equal(err.status, 401);
});
