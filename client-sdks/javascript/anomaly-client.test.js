/**
 * Comprehensive test suite for AI Anomaly Detector JavaScript Client SDK
 */

const { AnomalyClient, AnomalyClientError, RequestTimer } = require('./anomaly-client');
const { EventEmitter } = require('events');
const nock = require('nock');

const tick = () => new Promise(resolve => setImmediate(resolve));

describe('AnomalyClient', () => {
  let client;
  const baseUrl = 'http://test-anomaly-detector:4000';
  const apiKey = 'test-api-key';

  beforeEach(() => {
    client = new AnomalyClient(baseUrl, apiKey);
    nock.cleanAll();
  });

  afterEach(() => {
    nock.cleanAll();
  });

  describe('Initialization', () => {
    test('should initialize client with API key', () => {
      expect(client.baseUrl).toBe(baseUrl);
      expect(client.apiKey).toBe(apiKey);
      expect(client.headers['Authorization']).toBe(`Bearer ${apiKey}`);
      expect(client.headers['Content-Type']).toBe('application/json');
      expect(client.headers['User-Agent']).toBe('AnomalyClient-JavaScript/1.0');
    });

    test('should initialize client without API key', () => {
      const clientNoKey = new AnomalyClient(baseUrl);
      expect(clientNoKey.headers['Authorization']).toBeUndefined();
    });

    test('should normalize base URL', () => {
      const clientWithSlash = new AnomalyClient('http://test.com/');
      expect(clientWithSlash.baseUrl).toBe('http://test.com');
    });

    test('should set default options', () => {
      expect(client.timeout).toBe(30000);
      expect(client.retries).toBe(3);
    });

    test('should allow custom options', () => {
      const customClient = new AnomalyClient(baseUrl, apiKey, { timeout: 10000, retries: 5 });
      expect(customClient.timeout).toBe(10000);
      expect(customClient.retries).toBe(5);
    });
  });

  describe('Health Check', () => {
    test('should perform successful health check', async () => {
      const expectedResponse = { status: 'healthy', redis_connected: true };
      
      nock(baseUrl)
        .get('/health')
        .reply(200, expectedResponse);

      const result = await client.healthCheck();
      expect(result).toEqual(expectedResponse);
    });

    test('should handle health check failure', async () => {
      jest.spyOn(client, '_sleep').mockResolvedValue();
      nock(baseUrl)
        .get('/health')
        .times(3)
        .reply(500, { error: 'Redis connection failed' });

      await expect(client.healthCheck()).rejects.toThrow(AnomalyClientError);
    });
  });

  describe('Send Metric', () => {
    test('should send application metric successfully', async () => {
      const metricData = {
        service: 'test-service',
        endpoint: 'GET:/api/users',
        metrics: {
          response_time: 150,
          status_code: 200
        }
      };
      const expectedResponse = { status: 'success', metric_id: '12345' };

      nock(baseUrl)
        .post('/api/metrics')
        .reply(200, expectedResponse);

      const result = await client.sendMetric(metricData);
      expect(result).toEqual(expectedResponse);
    });

    test('should auto-add timestamp if not provided', async () => {
      const metricData = {
        service: 'test-service',
        endpoint: 'GET:/api/users',
        metrics: { response_time: 150 }
      };

      nock(baseUrl)
        .post('/api/metrics', (body) => {
          expect(body.timestamp).toBeDefined();
          expect(new Date(body.timestamp)).toBeInstanceOf(Date);
          return true;
        })
        .reply(200, { status: 'success' });

      await client.sendMetric(metricData);
    });

    test('should preserve existing timestamp', async () => {
      const timestamp = '2023-01-01T12:00:00.000Z';
      const metricData = {
        service: 'test-service',
        endpoint: 'GET:/api/users',
        metrics: { response_time: 150 },
        timestamp: timestamp
      };

      nock(baseUrl)
        .post('/api/metrics', (body) => {
          expect(body.timestamp).toBe(timestamp);
          return true;
        })
        .reply(200, { status: 'success' });

      await client.sendMetric(metricData);
    });
  });

  describe('Send Business Metric', () => {
    test('should send business metric successfully', async () => {
      const expectedResponse = { status: 'success', metric_id: '67890' };

      nock(baseUrl)
        .post('/api/business-metrics')
        .reply(200, expectedResponse);

      const result = await client.sendBusinessMetric(
        'daily_revenue',
        45000,
        [40000, 60000],
        { currency: 'USD' }
      );

      expect(result).toEqual(expectedResponse);
    });

    test('should handle business metric without optional parameters', async () => {
      nock(baseUrl)
        .post('/api/business-metrics', (body) => {
          expect(body.metric_name).toBe('simple_metric');
          expect(body.value).toBe(100);
          expect(body.expected_range).toBeUndefined();
          expect(body.metadata).toBeUndefined();
          expect(body.timestamp).toBeDefined();
          return true;
        })
        .reply(200, { status: 'success' });

      await client.sendBusinessMetric('simple_metric', 100);
    });
  });

  describe('Send Log', () => {
    test('should send log successfully', async () => {
      const expectedResponse = { status: 'success', log_id: 'log123' };

      nock(baseUrl)
        .post('/api/logs')
        .reply(200, expectedResponse);

      const result = await client.sendLog(
        'ERROR',
        'Database timeout',
        'payment-service',
        { user_id: '12345' }
      );

      expect(result).toEqual(expectedResponse);
    });

    test('should uppercase log level', async () => {
      nock(baseUrl)
        .post('/api/logs', (body) => {
          expect(body.log_level).toBe('ERROR');
          return true;
        })
        .reply(200, { status: 'success' });

      await client.sendLog('error', 'Test message', 'test-service');
    });

    test('should handle log without context', async () => {
      nock(baseUrl)
        .post('/api/logs', (body) => {
          expect(body.context).toBeUndefined();
          return true;
        })
        .reply(200, { status: 'success' });

      await client.sendLog('INFO', 'Test message', 'test-service');
    });
  });

  describe('Send Batch', () => {
    test('should send batch metrics successfully', async () => {
      const batchData = [
        {
          type: 'application',
          service: 'user-service',
          endpoint: 'GET:/api/users',
          metrics: { response_time: 150, status_code: 200 }
        },
        {
          type: 'business',
          metric_name: 'login_count',
          value: 1500
        }
      ];
      const expectedResponse = { status: 'success', processed: 2 };

      nock(baseUrl)
        .post('/api/batch')
        .reply(200, expectedResponse);

      const result = await client.sendBatch(batchData);
      expect(result).toEqual(expectedResponse);
    });
  });

  describe('Get Config', () => {
    test('should get configuration successfully', async () => {
      const expectedConfig = {
        redis_structures: { 'service-calls': 'cuckoo_filter' },
        version: '1.0.0'
      };

      nock(baseUrl)
        .get('/config')
        .reply(200, expectedConfig);

      const result = await client.getConfig();
      expect(result).toEqual(expectedConfig);
    });
  });

  describe('Error Handling', () => {
    beforeEach(() => {
      jest.spyOn(client, '_sleep').mockResolvedValue();
    });

    test('should handle network errors', async () => {
      nock(baseUrl)
        .get('/health')
        .replyWithError('Network error');

      await expect(client.healthCheck()).rejects.toThrow(AnomalyClientError);
    });

    test.each([400, 401, 403, 404, 409, 413, 422])('should preserve HTTP %i without retrying', async (statusCode) => {
      const request = nock(baseUrl)
        .get('/health')
        .reply(statusCode, { error: 'Request rejected' });

      await expect(client.healthCheck()).rejects.toMatchObject({
        name: 'AnomalyClientError', message: 'Request rejected', statusCode
      });
      expect(request.isDone()).toBe(true);
      expect(client._sleep).not.toHaveBeenCalled();
    });

    test('should preserve the final transient HTTP status', async () => {
      const request = nock(baseUrl).get('/health').times(3).reply(503, { error: 'Pending' });

      await expect(client.healthCheck()).rejects.toMatchObject({
        message: 'Request failed after 3 attempts: Pending', statusCode: 503
      });
      expect(request.isDone()).toBe(true);
    });

    test('should not retry an invalid success response', async () => {
      nock(baseUrl).get('/health').reply(200, 'invalid JSON');

      await expect(client.healthCheck()).rejects.toThrow(AnomalyClientError);
      expect(client._sleep).not.toHaveBeenCalled();
    });

    test('should reuse the POST key and payload through retries and generate a new key for another call', async () => {
      const keys = [];
      const bodies = [];
      const request = nock(baseUrl)
        .post('/api/metrics')
        .replyWithError('Connection reset')
        .post('/api/metrics')
        .reply(429, { error: 'Rate limited' })
        .post('/api/metrics')
        .reply(200, { status: 'success' })
        .post('/api/metrics')
        .reply(200, { status: 'success' });
      request.on('request', (req, _, body) => {
        keys.push(String(req.getHeader('idempotency-key')));
        bodies.push(body);
      });
      const metric = { service: 'test-service', endpoint: 'GET:/test', metrics: {} };

      await client.sendMetric(metric);
      await client.sendMetric(metric);

      expect(request.isDone()).toBe(true);
      expect(keys[0]).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
      expect(keys[1]).toBe(keys[0]);
      expect(keys[2]).toBe(keys[0]);
      expect(keys[3]).not.toBe(keys[0]);
      expect(bodies.slice(0, 3)).toEqual([bodies[0], bodies[0], bodies[0]]);
    });

    test('should retry on failure', async () => {
      nock(baseUrl)
        .get('/health')
        .times(2)
        .replyWithError('Network error')
        .get('/health')
        .reply(200, { status: 'healthy' });

      const result = await client.healthCheck();
      expect(result.status).toBe('healthy');
    });

    test('should fail after max retries', async () => {
      nock(baseUrl)
        .get('/health')
        .times(3)
        .replyWithError('Network error');

      await expect(client.healthCheck()).rejects.toThrow(AnomalyClientError);
    });
  });

  describe('Express Middleware', () => {
    test('should create Express middleware', () => {
      const middleware = client.expressMiddleware('test-service');
      expect(typeof middleware).toBe('function');
    });

    test.each([
      ['1024', 1024],
      [undefined, 0],
      ['-1', 0],
      ['invalid', 0],
    ])('should track a JSON response once and normalize content-length %s', async (header, expectedSize) => {
      let finishSend;
      client.sendMetric = jest.fn(() => new Promise(resolve => { finishSend = resolve; }));

      const middleware = client.expressMiddleware('test-service');
      
      // Mock Express req/res objects
      const req = {
        method: 'GET',
        path: '/api/users',
        route: { path: '/api/users' },
        get: jest.fn()
      };
      const res = Object.assign(new EventEmitter(), {
        statusCode: 200,
        get: jest.fn(),
        send: jest.fn(() => {
          res.get.mockReturnValue(header);
          res.emit('finish');
          return res;
        }),
        json: jest.fn(body => res.send(JSON.stringify(body)))
      });
      const next = jest.fn();

      const clock = jest.spyOn(Date, 'now')
        .mockReturnValueOnce(1000)
        .mockReturnValueOnce(1010);
      try {
        middleware(req, res, next);
        expect(next).toHaveBeenCalled();
        expect(client.sendMetric).not.toHaveBeenCalled();
        res.statusCode = 201;
        expect(res.json({ data: 'test' })).toBe(res);
        res.emit('finish');
        expect(client.sendMetric).not.toHaveBeenCalled();
      } finally {
        clock.mockRestore();
      }

      await tick();
      expect(client.sendMetric).toHaveBeenCalledTimes(1);
      const [metric] = client.sendMetric.mock.calls[0];
      expect(metric.service).toBe('test-service');
      expect(metric.endpoint).toBe('GET:/api/users');
      expect(metric.metrics.status_code).toBe(201);
      expect(metric.metrics.response_time).toBe(10);
      expect(metric.metrics.payload_size).toBe(expectedSize);
      finishSend();
    });

    test('should handle middleware options', () => {
      const middleware = client.expressMiddleware('test-service', {
        trackErrors: false,
        trackSuccesses: true,
        ignoreRoutes: ['/health']
      });

      // Mock request to ignored route
      const req = { path: '/health' };
      const res = {};
      const next = jest.fn();

      middleware(req, res, next);
      expect(next).toHaveBeenCalled();
    });
  });

  describe('Koa Middleware', () => {
    test('should create Koa middleware', () => {
      const middleware = client.koaMiddleware('test-service');
      expect(typeof middleware).toBe('function');
    });

    test('should preserve the application error and track the status Koa sends', async () => {
      let finishSend;
      client.sendMetric = jest.fn(() => new Promise(resolve => { finishSend = resolve; }));

      const middleware = client.koaMiddleware('test-service');
      
      // Mock Koa context
      const ctx = {
        method: 'GET',
        path: '/api/users',
        res: Object.assign(new EventEmitter(), {
          statusCode: 404,
          getHeader: jest.fn().mockReturnValue('1024')
        })
      };
      const error = new Error('Route failed');
      const next = jest.fn().mockRejectedValue(error);

      await expect(middleware(ctx, next)).rejects.toBe(error);

      ctx.res.statusCode = 503;
      ctx.res.emit('finish');
      expect(client.sendMetric).not.toHaveBeenCalled();
      await tick();
      expect(client.sendMetric).toHaveBeenCalledTimes(1);
      const callArgs = client.sendMetric.mock.calls[0][0];
      expect(callArgs.service).toBe('test-service');
      expect(callArgs.endpoint).toBe('GET:/api/users');
      expect(callArgs.metrics).toMatchObject({ status_code: 503, payload_size: 1024 });
      finishSend();
    });

    test('should cap scheduled and in-flight metrics while allowing new work after delivery', async () => {
      let finishSends;
      const delivery = new Promise(resolve => { finishSends = resolve; });
      client.sendMetric = jest.fn().mockReturnValue(delivery);
      const middleware = client.koaMiddleware('test-service');
      const complete = async (id) => {
        const ctx = {
          method: 'GET',
          path: `/requests/${id}`,
          res: Object.assign(new EventEmitter(), { statusCode: 200, getHeader: () => 0 })
        };
        await middleware(ctx, async () => {});
        ctx.res.emit('finish');
      };

      await Promise.all(Array.from({ length: 40 }, (_, id) => complete(id)));
      await tick();
      expect(client.sendMetric).toHaveBeenCalledTimes(32);
      expect(client.sendMetric.mock.calls[31][0].endpoint).toBe('GET:/requests/31');
      finishSends();
      await complete(40);
      await tick();
      expect(client.sendMetric).toHaveBeenCalledTimes(33);
    });
  });
});

describe('RequestTimer', () => {
  let client;
  let timer;

  beforeEach(() => {
    client = {
      sendMetric: jest.fn().mockResolvedValue({ status: 'success' })
    };
    timer = new RequestTimer(client, 'test-service', 'GET:/api/test');
  });

  test('should time successful requests', async () => {
    timer.start();
    
    // Simulate some work
    await new Promise(resolve => setTimeout(resolve, 10));
    
    await timer.end(200, { custom_metric: 'test' });

    expect(client.sendMetric).toHaveBeenCalled();
    const callArgs = client.sendMetric.mock.calls[0][0];
    expect(callArgs.service).toBe('test-service');
    expect(callArgs.endpoint).toBe('GET:/api/test');
    expect(callArgs.metrics.status_code).toBe(200);
    expect(callArgs.metrics.response_time).toBeGreaterThan(0);
    expect(callArgs.metrics.custom_metric).toBe('test');
  });

  test('should handle timer not started', async () => {
    await expect(timer.end()).rejects.toThrow('Timer not started');
  });

  test('should handle send metric errors gracefully', async () => {
    client.sendMetric = jest.fn().mockRejectedValue(new Error('Network error'));
    
    timer.start();
    
    // Should not throw
    await timer.end();
    
    expect(client.sendMetric).toHaveBeenCalled();
  });
});

describe('Integration Tests', () => {
  let client;

  beforeEach(() => {
    const url = process.env.ANOMALY_COLLECTOR_URL;
    if (!url) {
      throw new Error('Set ANOMALY_COLLECTOR_URL to the enhanced collector base URL');
    }
    client = new AnomalyClient(url, process.env.ANOMALY_API_KEY, {
      timeout: 5000,
      retries: 1
    });
  });

  test('should connect to a healthy enhanced collector', async () => {
    await expect(client.healthCheck()).resolves.toMatchObject({ status: 'healthy' });
  }, 10000);

  test('should ingest an application metric', async () => {
    await expect(client.sendMetric({
      service: 'test-integration',
      endpoint: 'GET:/api/test',
      metrics: { response_time: 100, status_code: 200 }
    })).resolves.toMatchObject({ status: 'success' });
  }, 10000);
});
