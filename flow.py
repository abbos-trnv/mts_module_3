"""Sequential Prefect flow; Docker CLI runs on the orchestrator host."""
from prefect import flow, task
from prefect.cache_policies import NO_CACHE
import lab


@task(cache_policy=NO_CACHE, retries=2, retry_delay_seconds=10)
def check_cluster():
    lab.check_cluster()


@task(cache_policy=NO_CACHE, retries=2, retry_delay_seconds=10)
def upload_input():
    lab.spark('hdfs', 'dfs', '-mkdir', '-p', lab.BASE + '/input')
    lab.spark('hdfs', 'dfs', '-put', '-f', '/app/data/sales.csv',
              lab.BASE + '/input/sales.csv')


@task(cache_policy=NO_CACHE, retries=0)
def transform_on_yarn():
    # Waits for the YARN application; a failed spark-submit fails this task.
    lab.spark('spark-submit', '--master', 'yarn', '--deploy-mode', 'cluster',
              '--num-executors', '2', '--executor-cores', '1',
              '--executor-memory', '1g', '--driver-memory', '1g',
              '--conf', 'spark.yarn.submit.waitAppCompletion=true',
              '--conf', 'spark.dynamicAllocation.enabled=false',
              '--conf', 'spark.yarn.appMasterEnv.PYSPARK_PYTHON=python3',
              '--conf', 'spark.executorEnv.PYSPARK_PYTHON=python3',
              '--conf', 'spark.sql.shuffle.partitions=2',
              '/app/job.py', '--input', lab.BASE + '/input/sales.csv',
              '--output', lab.BASE + '/output')


@task(cache_policy=NO_CACHE, retries=0)
def register_table():
    lab.beeline((lab.ROOT / 'table.sql').read_text(encoding='utf-8'))


@task(cache_policy=NO_CACHE, retries=2, retry_delay_seconds=5)
def verify_table():
    lab.verify()


@flow(name='module-5-spark-yarn-hive', log_prints=True, retries=0)
def processing_flow():
    # Normal task calls block: no downstream writes after an upstream failure.
    check_cluster()
    upload_input()
    transform_on_yarn()
    register_table()
    verify_table()


if __name__ == '__main__':
    processing_flow()
