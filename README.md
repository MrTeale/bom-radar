# BOM-Radar

[![MIT License][license-shield]][license-url]
[![LinkedIn][linkedin-shield]][linkedin-url]

BOM-Radar serves an animated GIF of the Australian Bureau of Meteorology (BOM)'s Radar for my current location (Brisbane, Australia) at [radar.lachlanteale.com](https://radar.lachlanteale.com).

## How It Works

The GIF is built ahead of time and cached, so a request never waits on BOM.

1. A scheduled Lambda (`handler.refresh`) runs every 5 minutes. It reads the BOM loop page and, if a new radar frame has been published, composites the frames into a GIF and writes it to S3. If nothing has changed it exits without downloading any images.
2. CloudFront serves the GIF from S3 with a short `Cache-Control` (`max-age=60`).
3. The original API Gateway endpoint (`handler.main`) still works. It returns the cached GIF from S3 and only builds one itself if the cache is empty.

If BOM is slow or unavailable, the last good GIF keeps being served.

## Built With
* [Python 3.12](https://www.python.org/)
* [AWS SAM](https://aws.amazon.com/serverless/sam/)
* [AWS Lambda](https://aws.amazon.com/lambda)
* [Amazon EventBridge](https://aws.amazon.com/eventbridge/)
* [Amazon S3](https://aws.amazon.com/s3/)
* [Amazon CloudFront](https://aws.amazon.com/cloudfront/)
* [AWS API Gateway](https://aws.amazon.com/api-gateway/)


## Installation

To install the necessary files to do development on this project, run:

```bash
pip install -r requirements-dev.txt
```

## Tests

```bash
pytest -q
```

The tests fake the BOM website and S3, so they run offline.

## Deployment

This project is deployed on AWS using SAM. Pushing to `master` deploys automatically via GitHub Actions, or manually:

```bash
sam build --use-container
sam deploy
```

The stack outputs include `CacheDistributionDomain`, the CloudFront domain serving the cached GIF.

### Pointing the custom domain at CloudFront

By default the CloudFront distribution is created without a custom domain, and `radar.lachlanteale.com` keeps pointing at API Gateway. To move the domain to CloudFront:

1. Request an ACM certificate for `radar.lachlanteale.com` in `us-east-1` and validate it.
2. Remove the existing API Gateway custom domain for `radar.lachlanteale.com`. An edge-optimised API Gateway domain holds the name on its own CloudFront distribution, and a name can only be attached to one distribution at a time.
3. Deploy with the certificate: add `CertificateArn=<arn>` to `parameter_overrides` in `samconfig.toml`.
4. Point the DNS record for `radar.lachlanteale.com` at the `CacheDistributionDomain` output.

The domain is unavailable between steps 2 and 4.

## Contributing

Contributions are what make the open source community such an amazing place to be learn, inspire, and create. Any contributions you make are **greatly appreciated**.

1. Fork the Project
2. Create your Feature Branch (`git checkout -b feature/AmazingFeature`)
3. Commit your Changes (`git commit -m 'Add some AmazingFeature'`)
4. Push to the Branch (`git push origin feature/AmazingFeature`)
5. Open a Pull Request

## License
[MIT](https://choosealicense.com/licenses/mit/)

## Contact

Lachlan Teale - [@mrteale](https://twitter.com/mrteale) - lachlanteale@gmail.com

Project Link: [https://github.com/mrteale/bom-radar](https://github.com/mrteale/bom-radar)

[license-shield]: https://img.shields.io/github/license/mrteale/bom-radar.svg?style=for-the-badge
[license-url]: https://github.com/mrteale/bom-radar/blob/master/LICENSE.txt
[linkedin-shield]: https://img.shields.io/badge/-LinkedIn-black.svg?style=for-the-badge&logo=linkedin&colorB=555
[linkedin-url]: https://linkedin.com/in/mrteale