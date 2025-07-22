import argparse
from Utils import ProjManager


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("-a", "--asset", type=str, help="Asset name")
    parser.add_argument("-j", "--job", type=str, help="Job name")
    parser.add_argument("-r", "--rnd", type=str, help="RnD name")
    parser.add_argument("-s", "--sequence", type=str, help="Sequence name")
    parser.add_argument("-sh", "--shot", type=str, help="Shot name")
    args = parser.parse_args()

    project = ProjManager("/mnt/Projects", "job_template.json")
    if args.job:
        project.set_job(args.job)

    else:
        parser.print_help()


if __name__ == "__main__":
    main()
